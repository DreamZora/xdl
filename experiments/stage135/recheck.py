"""Host-only acceptance: run the selected xumi, native EDA and design data in an empty root."""
import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import tomllib

from ..stage112 import oracle

HERE = Path(__file__).resolve().parent
LOG = HERE.parent / "stage112"


def require(test, why):
    if not test:
        raise ValueError(why)


def sandbox(compiler, config, chipdb, project, runs):
    tools = {name: (config.parent / path).absolute()
             for name, path in tomllib.loads(config.read_text()).items()}
    prefix = ["bwrap", "--die-with-parent", "--unshare-all", "--clearenv",
              "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
              "--setenv", "LD_LIBRARY_PATH", "/libs", "--setenv", "PATH", "/eda/bin"]

    def mount(file, dest):
        prefix.extend(["--ro-bind", file.resolve(strict=True), dest])

    # Preserve the relative locations of the EDA executables and data files.
    # Only nextpnr's external chip database has a compiled-in absolute path.
    mount(compiler, "/xumi")
    mount(Path("/bin/sh"), "/bin/sh")
    mount(chipdb, chipdb)
    mount(project, "/project")
    binaries = [compiler, Path("/bin/sh")]
    locations = {}
    for name, path in tools.items():
        if name == "model":
            locations[name] = "/project/cells.v"
            shutil.copyfile(path, project / "cells.v")
        else:
            locations[name] = "/eda/bin/" + path.name
            binaries.append(path)
            mount(path, locations[name])
    (project / "tools.toml").write_text("".join(f'{k} = "{v}"\n' for k, v in locations.items()))
    abc = tools["yosys"].with_name("yosys-abc")
    mount(abc, "/eda/bin/yosys-abc")
    binaries.append(abc)
    share = tools["yosys"].parents[1] / "share/yosys"
    for item in [share / "ice40", *share.glob("*.v")]:
        mount(item, "/eda/share/yosys/" + item.name)
    ivl = tools["iverilog"].parents[1] / "lib/x86_64-linux-gnu/ivl"
    for dest in ["/eda/lib/x86_64-linux-gnu/ivl", "/eda/x86_64-linux-gnu/ivl"]:
        mount(ivl, dest)
    binaries += [ivl / "ivl", ivl / "ivlpp", ivl / "vvp.tgt", *ivl.glob("*.vpi")]

    libs = {}
    for file in binaries:
        result = subprocess.run(["ldd", file], text=True, capture_output=True, timeout=15)
        if result.returncode and file == compiler and "not a dynamic executable" in result.stderr:
            continue
        require(result.returncode == 0 and "not found" not in result.stdout, (file, result))
        for lib in re.findall(r"(/\S+) \(0x", result.stdout):
            path = Path(lib)
            require("python" not in path.name.lower(), (file, lib))
            libs[path.name] = path
    for name, path in libs.items():
        mount(path, path if name.startswith("ld-linux") else "/libs/" + name)
    prefix += ["--bind", runs, "/runs", "--chdir", "/project", "/xumi"]
    return prefix


def inputs(folder):
    for name in ["origin.toml", "tiles.toml", "hx.toml", "hx8k.pcf"]:
        shutil.copyfile(HERE / name, folder / name)
    for side in ("before", "after"):
        shutil.copyfile(LOG / side / "try1.xum", folder / f"{side}.xum")
    shutil.copyfile(LOG / "pins.pcf", folder / "hx1k.pcf")
    shutil.copyfile(HERE.parent / "stage36a/data.hex", folder / "data.hex")
    shutil.copyfile(LOG / "ports.xumt", folder / "ports.xumt")
    (folder / "log.jsonl").write_text("".join(json.dumps(v) + "\n" for v in oracle.rows()))
    for target in ("hx1k", "hx8k"):
        original = (HERE / f"{target}.toml").read_text()
        (folder / f"{target}.toml").write_text(original.replace("../stage112/pins.pcf", "hx1k.pcf"))


def verify(report, path):
    require(json.loads((path / "comparison.json").read_text()) == report, "report mismatch")
    require(report["period_ps"] == 40000 and report["target"]["seeds"] == [1, 7, 41],
            "wrong timing target or seed group")
    require(report["timing"]["status"] == "incomplete" and not report["timing"]["signoff"],
            "unexpected sign-off")
    require(report["budget"] == {"passed": True, "violations": []}, report["budget"])
    result = {}
    for side, count in [("old", 60), ("new", 45)]:
        data = report[side]
        require(data["mapped"] == dict(lut=count, ff=59, ram=1, dsp=0, other=0), data["mapped"])
        require(data["model"]["observations"] == 2089, "missing mapped sample")
        for seed, row in zip([1, 7, 41], data["routes"], strict=True):
            place = path / side / str(seed)
            require(row["seed"] == seed and row["logic"] == 104, row["seed"])
            restored = row["readback"]
            require(restored["ram_init_bits"] == 4096 and restored["lut_bits"] == 1664,
                    "missing bitstream data")
            require(restored["model"] == row["model"] == data["model"], "incomplete replay")
            require((place / "design.bin").read_bytes() == (place / "roundtrip.bin").read_bytes(),
                    "bitstream round-trip failed")
            require((place / "restored.out").read_bytes() == (place / "routed.out").read_bytes()
                    == (path / side / "mapped.out").read_bytes(), "different model output")
            paths = row["paths"]
            require(paths["input"]["slack_ps"] is None and paths["output"]["slack_ps"] is None,
                    "unmodeled pad slack")
            for arc in paths.values():
                for end in ["start", "end"]:
                    require(arc[end]["status"] in ["direct", "cone"] and arc[end]["sources"],
                            "missing endpoint")
                    for source in arc[end]["sources"]:
                        src = path.parent.parent / "project" / source["source"]
                        line = src.read_text().splitlines()[source["line"]-1]
                        name = line[source["column"]-1:source["end_column"]-1]
                        require(source["path"] == "event_log." + name, source)
            raw = json.loads((place / "report.json").read_text())
            critical, = [p for p in raw["critical_paths"] if p["from"] == p["to"]]
            delay = round(sum(a["delay"] for a in critical["path"]) * 1000)
            require(delay == paths["setup"]["delay_ps"] and
                    40000-delay == paths["setup"]["slack_ps"], "inconsistent path")
            result.setdefault(side, []).append(delay)
    require([b-a for a, b in zip(result["old"], result["new"], strict=True)]
            == [r["delay_ps"] for r in report["delta"]["routes"]], "not paired")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--tools", type=Path, required=True)
    parser.add_argument("--chipdb", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    root = args.out.resolve()
    project, runs = root / "project", root / "runs"
    project.mkdir(parents=True)
    runs.mkdir()
    inputs(project)
    command = sandbox(args.compiler, args.tools, args.chipdb.resolve(), project, runs)

    def run(label, target, timing="ports.xumt", status=0, error=None):
        invocation = [*command, "diff", "before.xum", "after.xum", "--image", "DATA=data.hex",
                      "--timing", timing, "--toolchain", "tools.toml", "--target", target + ".toml",
                      "--physical-out", "/runs/" + label, "--json"]
        result = subprocess.run(invocation, text=True, capture_output=True, timeout=300)
        require(result.returncode == status, (label, result.returncode, result.stderr, result.stdout[:500]))
        if error:
            require(error in result.stderr and not result.stdout, (label, result.stderr))
            print(label, result.stderr.strip(), flush=True)
            return
        return json.loads(result.stdout)["physical"]

    base = (project / "hx1k.toml").read_text()
    clocks = (project / "ports.xumt").read_text()
    (project / "bad.xumt").write_text("\n".join(l for l in clocks.splitlines() if "input freeze" not in l))
    run("missing", "hx1k", "bad.xumt", 1, "E_PHYSICAL_TIMING")
    (project / "duplicate.toml").write_text(base.replace("[1, 7, 41]", "[1, 1]"))
    run("duplicate", "duplicate", status=1, error="unique seeds")
    for part in ["hx1k", "hx8k"]:
        result = run(part, part)
        print(part, result["versions"], verify(result, runs / part), flush=True)
    run("hx1k", "hx1k", status=1, error="new output directory")
    one = base.replace("[1, 7, 41]", "[41]")
    (project / "strict.toml").write_text(one.replace("delay_ps = 700", "delay_ps = 0"))
    issues = run("strict", "strict", status=1)["budget"]["violations"]
    require(len(issues) == 1 and issues[0]["quantity"] == "delay_ps"
            and issues[0]["increase"] > 0 and issues[0]["seed"] == 41, issues)
    print("strict", issues, flush=True)
    (project / "single.toml").write_text(one)
    (project / "fast.xumt").write_text(clocks.replace("40ns", "1ns"))
    issues = run("fast", "single", "fast.xumt", 1)["budget"]["violations"]
    require({v["side"] for v in issues if v["quantity"] == "slack_ps" and v["value"] < 0}
            == {"old", "new"}, issues)
    print("fast", issues, flush=True)
    shutil.copyfile(HERE / "log.jsonl", project / "short.jsonl")
    (project / "gates.toml").write_text(one.replace('"rtlil"', '"gates"').replace("log.jsonl", "short.jsonl"))
    run("gates", "gates", status=1, error="E_PHYSICAL_CAPACITY")
    require(not (runs / "gates/old/41/design.asc").exists(), "unexpected over-capacity placement")
    model = project / "cells.v"
    model.rename(project / "saved.v")
    run("absent", "single", status=1, error="cells.v")
    saved = (project / "saved.v").read_text()
    init = "memory[10*16 + i] = INIT_A[16*i +: 16];"
    require(saved.count(init) == 1, "wrong RAM model for the fault")
    # Physical lane 13 is logical bit 11; word 173 is group A, offset 13.
    model.write_text(saved.replace(init, init[:-1] + " ^ (i == 13 ? 16'h2000 : 0);"))
    run("wrong_model", "single", status=1, error="mapped.current: expected 175 after")
    (project / "saved.v").replace(model)
    recovered = run("recovery", "single")
    require(recovered["budget"]["passed"] and recovered["new"]["routes"][0]["readback"]["model"]
            ["observations"] == 2089, "failed recovery")
    print("recovered", flush=True)


if __name__ == "__main__":
    main()
