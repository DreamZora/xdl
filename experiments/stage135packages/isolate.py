"""Host fixture. Run only the installed Xumi and explicitly selected EDA binaries in bwrap."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CORNERS = ("fast_1p32V_m40C", "typ_1p20V_25C", "slow_1p08V_125C")


def runtimes(programs):
    libs = set()
    for program in programs:
        info = subprocess.run(["ldd", program], text=True, capture_output=True)
        if info.returncode and "not a dynamic executable" not in info.stderr:
            raise RuntimeError(info.stderr)
        for line in info.stdout.splitlines():
            if "not found" in line or "python" in line.lower():
                raise RuntimeError(f"{program}: {line}")
            path = line.split("=>")[-1].strip().split()[0]
            if path.startswith("/"):
                libs.add(Path(path))
    return libs


def isolate(xumi, work, tools, ice_root):
    work.mkdir(parents=True, exist_ok=True)
    ivl = tools["iverilog"].parents[1] / "x86_64-linux-gnu/ivl"
    yosys = ice_root / "share/yosys"
    # The Icarus driver uses /bin/sh to connect its native preprocessor and compiler.
    native = {xumi, Path("/bin/sh"), *tools.values()}
    libs = runtimes([*native, *(ivl / name for name in ("ivl", "ivlpp", "vvp.tgt", "system.vpi"))])
    files = native | libs | {ivl, ice_root / "share/nextpnr/ice40", Path("/usr/share/tcltk/tcl8.6")}
    for directory in (yosys, yosys / "ice40"):
        files.update(p for p in directory.iterdir() if p.suffix in (".v", ".vh", ".lib", ".txt"))
    cmd = ["bwrap", "--die-with-parent", "--unshare-all", "--clearenv",
           "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp"]
    for path in sorted(files):
        cmd.extend(["--ro-bind", path, path])
    custom = {str(p.parent) for p in libs if not str(p).startswith(("/usr/lib/", "/lib"))}
    if custom:
        cmd.extend(["--setenv", "LD_LIBRARY_PATH", ":".join(sorted(custom))])
    return [*cmd, "--bind", work, work, "--chdir", work, xumi]


def invoke(cmd, *args, error=None):
    result = subprocess.run([*cmd, *args], text=True, capture_output=True, timeout=180)
    if error is None:
        if result.returncode:
            raise AssertionError((args, result.stderr))
        return json.loads(result.stdout)
    if result.returncode == 0 or error not in result.stderr:
        raise AssertionError((args, error, result.returncode, result.stderr))


def task(xumi, work, tools, folder, *names):
    package = work / "package"
    shutil.copytree(ROOT / "extensions" / folder, package)
    lock = work / "lock.json"
    command = [*xumi, "extensions", "--extension", package]
    invoke(command, "--write-lock", lock)
    command += ["--locked", lock, "--trust"]
    for name in names:
        command.extend(["--tool", f"{name}={tools[name]}"])

    def run(name, directory, *, error=None, data=None, params=(), check=False, **inputs):
        args = ["--run", name, "--out", directory]
        if check:
            args.append("--check")
        for item in params:
            args.extend(["--param", item])
        if data:
            args.extend(["--data", data])
        for key, value in inputs.items():
            args.extend(["--input", f"{key}={value}"])
        result = invoke(command, *args, error=error)
        if error:
            if not check and directory.exists():
                raise AssertionError(f"{name} left stale output")
        else:
            receipt = json.loads((directory / "task.json").read_text())
            if check:
                receipt["verified"] = True
            if result != receipt:
                raise AssertionError(f"{name} inconsistent task receipt")
        return result
    return run


def io_check(xumi, work, tools):
    run = task(xumi, work, tools, "ice40/io_native", "iverilog", "vvp")
    shutil.copytree(HERE / "io", work / "io")
    source = work / "io"
    design = dict(model=tools["yosys"].parents[1] / "share/yosys/ice40/cells_sim.v",
                  netlist=source / "register.v", bench=source / "tb.v", data=source / "stimulus.txt")
    run("ice40.io:replay_sv", work / "sv", **design, expected=source / "expected-v.txt", error="line 1")
    run("iceio", work / "v", **design, expected=source / "expected-sv.txt", error="line 1")
    outputs = {}
    for name, dialect in [("iceio", "v"), ("ice40.io:replay_sv", "sv")]:
        out = work / dialect
        report = run(name, out, **design, expected=source / f"expected-{dialect}.txt")
        if report["task"] != ("ice40.io:replay" if dialect == "v" else name):
            raise AssertionError(report["task"])
        outputs[dialect] = (out / "run.log").read_text().splitlines()

        alt = source / "custom.v"
        alt.write_text((source / "tb.v").read_text().replace("module tb;", "module capture$first;"))
        custom = {**design, "bench": alt, "expected": source / f"expected-{dialect}.txt"}
        repeat = work / f"custom-{dialect}"
        run(name, repeat, **custom, params=["top=bad top"], error="E_PARAM")
        run(name, repeat, **custom, params=["top=tb"], error="tb")
        custom["params"] = ["top=capture$first"]
        result = run(name, repeat, **custom)
        if result["steps"][2]["args"][3] != "capture$first" or result["steps"][0]["args"][3] != "io_probe":
            raise AssertionError("the top override must only select the user's simulation")
        log = repeat / "run.log"
        original = log.read_bytes()
        log.write_bytes(original + b"extra sample\n")
        run(name, repeat, **custom, check=True, error="E_STALE_TASK")
        log.write_bytes(original)
        run(name, repeat, **custom, check=True)
    return outputs


def pll_check(xumi, work, tools):
    run = task(xumi, work, tools, "lab/pll_native", "iverilog", "vvp", "sta")
    shutil.copytree(ROOT / "examples/stage54pll", work / "pll tests")
    (work / "stage9b").mkdir()
    for stem in ("SampleReg.xum", "SampleTop.xum", "FastToggle.xum"):
        shutil.copyfile(ROOT / "examples/stage9b" / stem, work / "stage9b" / stem)
    project = work / "pll tests/project.toml"
    contents = project.read_text()
    for before, after, code in [
        ("200000000", "199999999", "E_RATE"), ("phase_deg = 0", "phase_deg = 90", "E_RELATION"),
        ("0101010101010101", "1101010101010101", "E_EVENT SINK 1")
    ]:
        project.write_text(contents.replace(before, after))
        run("lab.pll:verify", work / "project", project=project, error=code)
    project.write_text(contents)
    archived = json.loads((ROOT / "experiments/stage54pll/results.json").read_text())
    summary = {}
    for case, key in (("project", "historical"), ("double", "independent")):
        out = work / case
        run("lab.pll:verify", out, project=work / f"pll tests/{case}.toml")
        actual = json.loads((out / "results.json").read_text())
        expected = archived[key]
        if actual["events"] != expected["events"]:
            raise AssertionError(f"{case}: simulation events")
        for attr in ("report", "readback", "endpoints"):
            if actual["clock_check"][attr] != expected["clock_check"][attr]:
                raise AssertionError(f"{case}: STA {attr}")
        summary[case] = {"edges": len(actual["events"]["RISE"]), "locks": actual["events"]["LOCK"],
                         "clock_check": actual["clock_check"]}
    verify = [*xumi, "clock_model", project, "--primitive", work / "package/primitive.toml",
              "--verify", work / "project/clock"]
    for file, before, after, error in [
        ("actual.sdc", "pll/FAST", "pll/LOCK", "E_CLOCK_BINDING"),
        ("clocks.log", "WIRE sink/clk fast", "WIRE sink/clk clk", "E_PIN_BINDING"),
        ("events.log", "RISE 55000", "RISE 55001", "E_EVENT RISE 2"),
        ("wrapper.v", ".clk(fast)", ".clk(clk)", "E_STALE_MODEL"),
    ]:
        path = work / "project/clock" / file
        saved = path.read_text()
        path.write_text(saved.replace(before, after))
        invoke(verify, error=error)
        path.write_text(saved)
    invoke(verify)
    return summary


def ihp_check(xumi, work, tools, liberty):
    cases = {
        "timing": ("PipeAdd", 82, dict(source="examples/stage10/PipeAdd.xum",
                                      clock="examples/stage10/p10.xumt", ports="examples/stage10/ports.xumt")),
        "clockpaths": ("LevelBridge", 4, dict(source="examples/clocks/level.xum",
                                               clock="experiments/stage24/generated.xumt",
                                               relation="experiments/stage24/generated.toml")),
        "dual": ("EventMeter", 124, dict(source="examples/stage61/EventMeter.xum",
                                         lib="examples/stage61/Toggle.xum",
                                         budgets="examples/stage63/budgets.xumt",
                                         relation="examples/stage63/related.toml")),
    }
    models = {}
    for corner in CORNERS:
        model = liberty / f"sg13g2_stdcell_{corner}.lib"
        models[corner.split("_")[0]] = Path(shutil.copy(model, work))
    results = {}
    prior = None
    for suffix, version in [("", "1.2.0"), ("_v13", "1.3.0"), ("_v131", "1.3.1")]:
        package = work / version
        run = task(xumi, package, tools, f"ihp/sg13g2{suffix}_native", "yosys", "abc", "sta")
        if prior:
            invoke(xumi, "extensions", "--extension", package / "package", "--locked", prior,
                   error="E_LOCK")
        prior = package / "lock.json"
        results[version] = {}
        for name, (top, count, files) in cases.items():
            directory = package / name
            inputs = {key: Path(shutil.copy(ROOT / path, package)) for key, path in files.items()}
            if version == "1.3.1" and name == "timing":
                fast = models["fast"]
                fast.write_bytes(models["typ"].read_bytes())
                run("ihp.sg13g2:timing", directory, **inputs, **models, error="E_CORNER")
                shutil.copy(liberty / fast.name, fast)
            task_info = run(f"ihp.sg13g2:{name}", directory, **inputs, **models)
            lock = task_info["lock"]["packages"]["ihp.sg13g2"]
            report = json.loads((directory / "sta/report.json").read_text())
            if (lock["schema"] != 2 or lock["version"] != version or report["top"] != top
                    or set(report["views"]) != set(CORNERS)
                    or report["status"] != ("checked" if name == "clockpaths" else "met")):
                raise AssertionError((version, name, report["status"]))
            for corner, view in report["views"].items():
                checks = view["checks" if name == "timing" else "points"]
                actual = {(item["start"], item["end"], item["mode"]) for item in checks}
                if (view["expected"] != count or view["observed"] != count or len(actual) != count
                        or view["missing"] or view["waived"] or view["violations"]
                        or any((a, b, mode) not in actual for a, b, _ in actual for mode in ("min", "max"))):
                    raise AssertionError((version, name, corner, "endpoint mismatch"))
                if name == "clockpaths" and {c["stage"] for c in checks} != {1, 2}:
                    raise AssertionError((version, corner, "incomplete chain"))
            results[version][name] = {k: view["observed"] for k, view in report["views"].items()}
            if name == "dual":
                results[version]["inactive"] = inactive_ports(run, package, version, inputs, models)
    return results


def inactive_ports(run, package, version, inputs, models):
    """Add one constant and one unused port without removing any dynamic endpoints."""
    source, budgets = inputs["source"], inputs["budgets"]
    variant = source.read_text().replace("in offer:", "in spare: bit @tx, out marker: bit @tx, in offer:")
    source.write_text(variant.replace("drive sent =", "drive marker = 1\n        drive sent ="))
    budgets.write_text(budgets.read_text().replace(
        "    input offer", "    input spare relative rising(tx_clk) min 0.1ns max 0.2ns\n"
        "    output marker relative rising(tx_clk) min -0.05ns max 0.15ns\n    input offer"))
    out = package / "inactive"
    run("ihp.sg13g2:dual", out, **inputs, **models, error="E_PATH" if version == "1.2.0" else None)
    if version == "1.2.0":
        return "E_PATH"
    report = json.loads((out / "sta/report.json").read_text())
    counts = report["endpoint_inventory"]["counts"]
    if (counts != {"constant": 1, "unused": 1, "timed": 12, "missing": 0}
            or any(view["observed"] != 124 for view in report["views"].values())):
        raise AssertionError((version, counts))
    return counts


def check(exe, ice_root, eda_root, nextpnr, icestorm, liberty):
    from .product.check import run as product
    from .ram.check import run as ram

    tools = {name: eda_root / "bin" / name for name in ("iverilog", "vvp", "sta")}
    tools.update(yosys=ice_root / "bin/yosys", abc=ice_root / "bin/yosys-abc",
                 nextpnr=nextpnr, icepack=ice_root / "bin/icepack")
    report = {}
    with tempfile.TemporaryDirectory(prefix="xumi-native-") as tmp:
        for name, fn, extra in [("io", io_check, []), ("pll", pll_check, []),
                                ("product", product, [icestorm]), ("ram", ram, []),
                                ("ihp", ihp_check, [liberty])]:
            work = Path(tmp) / name
            command = isolate(exe, work, tools, ice_root)
            report[name] = fn(command, work, tools, *extra)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("exe", "ice-root", "eda-root", "nextpnr", "icestorm", "liberty"):
        parser.add_argument(f"--{option}", type=lambda s: Path(s).resolve(strict=True), required=True)
    print(json.dumps(check(**vars(parser.parse_args())), indent=2))
