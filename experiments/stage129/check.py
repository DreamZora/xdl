"""Run native resource commands offline and check them against fresh independent netlists."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from experiments.rtl_map.audit import require
from experiments.stage13.hardware import logic
from experiments.stage55install.__main__ import runtimes
from experiments.stage113.hold.oracle import rows, station_source
from experiments.stage113.synth import SCRIPT
from experiments.stage113.synth.check import replay
from experiments.stage113.synth.oracle import addresses, memory

HERE = Path(__file__).resolve().parent
CASES = HERE.parent / "stage113"
SV = ("--synth", "sv", "--yosys", "/usr/bin/yosys")
ALL = ("--synth", "all", "--yosys", "/usr/bin/yosys")
POLICY = ("--budget", "ram.toml")
STATION = ("--lib", "station.xum")
RAM = ("ram.xum", "-P", "D=3")
EXITS = {"ok": 0, "exceeded": 2, "tool_failed": 3, "incomparable": 4, "uncovered": 5}


def prepare(root):
    for name in ("base", "rewire"):
        (root / f"{name}.xum").write_text(station_source(name))
    shutil.copy(CASES / "hold/station/station.xum", root)
    for name in ("old", "equivalent"):
        shutil.copy(CASES / f"synth/address/{name}.xum", root)
    shutil.copy("examples/storage/ram.xum", root)
    shutil.copy(HERE / "ram.toml", root)


def isolated(root, compiler, yosys):
    # Only mount the named ELF files and the generic techmap. Do not expose
    # Yosys's entire data directory, which can contain optional Python tools.
    base = ["bwrap", "--unshare-all", "--die-with-parent", "--clearenv", "--dev", "/dev",
            "--proc", "/proc", "--tmpfs", "/tmp", "--ro-bind", root, root,
            "--chdir", root, "--ro-bind", compiler, "/xumi"]
    if "INTERP" in subprocess.check_output(["readelf", "-l", compiler], text=True):
        for path in runtimes(compiler):
            base += ["--ro-bind", path, path]
    eda = ["--ro-bind", yosys, "/usr/bin/yosys", "--ro-bind",
           yosys.parents[1] / "share/yosys/techmap.v", "/usr/share/yosys/techmap.v"]
    for path in runtimes(yosys):
        if path not in base:
            eda += ["--ro-bind", path, path]

    def run(*args, status="ok", error=None):
        cmd = [*base, *(eda if "--yosys" in args else []), "/xumi", *args]
        res = subprocess.run(cmd, capture_output=True, timeout=120)
        detail = args, res.returncode, res.stderr[:500], res.stdout[:300]
        if error:
            require(res.returncode == 1 and not res.stdout and error.encode() in res.stderr, detail)
            return
        require(res.returncode == EXITS[status], detail)
        if "--emit" in args:
            require(not res.stderr and res.stdout, detail)
            return res.stdout
        doc = json.loads(res.stdout)
        report = doc["synthesis"] if args[0] == "diff" else doc
        require(report["status"] == status, detail)
        return doc

    return run, [*base, "/xumi"]


def station_hierarchy(work, yosys, hierarchy):
    script = ("read_verilog -sv dut.sv; hierarchy -check -auto-top; synth -noabc; "
              "check -assert; scc -expect 0; write_json hierarchy.json")
    subprocess.run([yosys, "-qp", script], cwd=work, check=True, timeout=120)
    modules = json.loads((work / "hierarchy.json").read_bytes())["modules"]
    paths = {"publish": "publish"}
    for name, cell in modules["publish"]["cells"].items():
        if cell["type"] in modules:
            paths[f"publish.{name}"] = cell["type"]
    require(paths == hierarchy["paths"] and len(paths) == 4, paths)
    counts = {}
    for path, symbol in paths.items():
        gates = {k: c for k, c in modules[symbol]["cells"].items() if c["type"] not in modules}
        local = logic(modules[symbol] | {"cells": gates})
        counts[path] = local["flops"]
        measured = hierarchy["definitions"][symbol]
        require(measured["flops"] == counts[path] == (1 if path == "publish" else 5), path)
        require(measured["comb_cells"] == local["combinational"] == 0, path)
        require(measured["comb_levels"] == local["depth"] == 0, path)
    return counts


def reference(root, prefix, yosys, args, case, hierarchy=None):
    """Separate Yosys process, stage-13 graph traversal and stage-113 pin oracles."""
    with TemporaryDirectory(dir=root) as tmp:
        work = Path(tmp)
        command = [*prefix, *args]
        sv = subprocess.check_output([*command, "--emit", "sv"], timeout=30)
        (work / "dut.sv").write_bytes(sv)
        subprocess.run([yosys, "-qp", SCRIPT], cwd=work, check=True, timeout=120)
        module = json.loads((work / "cells.json").read_bytes())["modules"][case[0]]
        cells = logic(module)
        latches = sum("LATCH" in c["type"] for c in module["cells"].values())
        measured = dict(flops=cells["flops"], latches=latches,
                        comb_cells=cells["combinational"], comb_levels=cells["depth"])
        if hierarchy is not None:
            measured["local_flops"] = station_hierarchy(work, yosys, hierarchy)
        return measured | replay(work, command, case)


def compare(name, diff, references):
    require(diff["format"] == "xumi-diff-v1" and diff["changed"], name)
    report = diff["synthesis"]
    delta = report["comparison"]["generic"]["sv"]["mapped"]
    for side, ref in zip(("old", "new"), references, strict=True):
        actual = report[side]["generic"]["sv"]["mapped"]
        require(actual["area_cells"] == ref["flops"] + ref["latches"] + ref["comb_cells"],
                (name, side, actual))
        for key in ("flops", "latches", "comb_cells", "comb_levels"):
            require(actual[key] == ref[key], (name, side, key, actual[key], ref[key]))
            require(delta[key] == references[1][key] - references[0][key], (name, delta))


def exercise(root, run, prefix, yosys):
    def oracle(args, case, hierarchy=None):
        return reference(root, prefix, yosys, args, case, hierarchy)

    station = run("diff", "base.xum", "rewire.xum", *STATION, *SV, "--json")
    results = []
    for side, edit in (("old", "base"), ("new", "rewire")):
        case = ("publish", dict(clk=1, rst=1, west=5, east=5, north=5, good=1),
                dict(a=5, b=5, c=5, valid=1), list(rows("publish", 5, edit)))
        src = station["synthesis"][side]
        results.append(oracle((edit + ".xum", *STATION), case, src["generic"]["sv"]["hierarchy"]))
        require(src["estimate"]["register_bits"] == station[side]["metrics"]["register_bits"] == 16,
                "declared state")
        require(set(src["paths"]) == {"publish", "publish.x", "publish.y", "publish.z"}, side)
        leaf, = {src["paths"][f"publish.{child}"] for child in "xyz"}
        require(src["definitions"][leaf]["local"]["register_bits"] == 5, leaf)
    require([row["flops"] for row in results] == [16, 11], results)
    require([c["path"] for c in station["changes"]] == ["publish.y.reading"], station["changes"])
    compare("rewire", station, results)

    neutral = run("diff", "old.xum", "equivalent.xum", *SV, "--json")
    address = [oracle((file,), addresses(False)) for file in ("old.xum", "equivalent.xum")]
    require([neutral[s]["metrics"]["logic_ops"] for s in ("old", "new")] == [2, 3], "XOR")
    require(address[0] == address[1] and address[0]["comb_cells"] == 12
            and address[0]["comb_levels"] == 5, address)
    compare("neutral", neutral, address)

    ram = [oracle(("ram.xum", "-P", f"D={d}"), memory(d)) for d in (3, 4, 5)]
    for depth, status in ((5, "exceeded"), (4, "ok")):
        change = run("diff", "ram.xum", "ram.xum", *SV, "--json", *POLICY,
                     "--old", "-P", "D=3", "--new", "-P", f"D={depth}", status=status)
        compare("depth", change, [ram[0], ram[depth - 3]])
        rules = {r["metric"]: r["status"] for r in change["synthesis"]["budget"]}
        require(rules == {"estimate.storage_bits": "ok", "sv.mapped.flops": status,
                          "sv.mapped.comb_levels": status}, rules)
    return dict(station=results, neutral=address, ram=ram)


def inventory(root, run):
    baseline = run("resources", *RAM, *ALL)
    (root / "before.json").write_text(json.dumps(baseline))
    changed = run("resources", "ram.xum", "-P", "D=5", *ALL, "--compare", "before.json",
                  *POLICY, status="exceeded")
    delta = changed["comparison"]
    require(set(delta["generic"]) == {"sv", "v", "rtlil", "gates"}, "synthesis formats")
    require(delta["estimate"]["storage_bits"] == 16 and list(delta["edits"]) == ["Ram.cells"],
            delta["edits"])
    for fmt, change in delta["generic"].items():
        require(change["mapped"]["flops"] == 16, (fmt, change))
        require(change["mapped"]["comb_cells"] == (48 if fmt == "gates" else 43), (fmt, change))
        for depth, report in ((3, baseline), (5, changed)):
            raw = report["generic"][fmt]["raw"]
            wanted = ("expanded", 0, 0, 0) if fmt == "gates" else ("matched", depth * 8, 1, 1)
            actual = (raw["bank_check"], raw["storage_bits"], raw["read_ports"], raw["write_ports"])
            require(actual == wanted and raw["bank_mismatch_count"] == 0 and not raw["bank_mismatches"], (fmt, raw))
    run("resources", *RAM, *SV, "--compare", "before.json", status="incomparable")
    run("diff", "old.xum", "ram.xum", "--json", *SV, status="incomparable")
    failed = run("diff", "ram.xum", "ram.xum", "--json", "--synth", "sv",
                 "--yosys", "/missing", status="tool_failed")
    require(failed["synthesis"]["code"] == "E_TOOL", failed["synthesis"])
    absent = run("resources", *RAM, *POLICY, status="uncovered")
    require(not absent["generic"], "unmeasured cells reported")
    run("resources", *RAM, *SV, *POLICY, status="uncovered")
    require(run("resources", *RAM, *ALL, "--verify-report", "before.json") == baseline,
            "synthesis recovery")
    (root / "map.json").write_bytes(run(*RAM, "--emit", "netmap"))
    current = run("resources", *RAM, "--verify-map", "map.json")
    (root / "source.json").write_text(json.dumps(current))
    run("resources", "ram.xum", "--verify-map", "map.json", error="E_STALE_MAP")
    run("resources", "ram.xum", "--verify-report", "source.json", error="E_STALE_REPORT")
    require(run("resources", *RAM, "--verify-map", "map.json", "--verify-report", "source.json")
            == current, "logical recovery")
    return {fmt: data["mapped"]["comb_cells"] for fmt, data in delta["generic"].items()}


def manifest(root, run):
    files = ("experiments/stage14/xumi.toml", "experiments/stage14/xumi.lock",
             "experiments/stage14/queue.toml", "experiments/stage14/grant.toml",
             "experiments/stage14/serial.toml", "examples/fifo2/next.xum",
             "examples/uart/UartTx.xum", "examples/round_robin/Grant.xum",
             "examples/round_robin/RoundRobinTx.xum", "examples/round_robin/first.jsonl",
             "examples/round_robin/board.xumt")
    for source in files:
        target = root / source
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    args = ("resources", "experiments/stage14/xumi.toml")
    prior = run(*args)
    require(prior["inputs"]["traces"]["first"]["checked"] == 35, "manifest test not run")
    require(prior["estimate"]["state_bits"] == 70, "unexpected project state")
    changed = root / "examples/round_robin/Grant.xum"
    data = changed.read_bytes()
    changed.write_bytes(b"// after lock\n" + data)
    run(*args, error="E_LOCK")
    changed.write_bytes(data)
    require(run(*args) == prior, "dependency recovery")
    return prior["estimate"]["state_bits"]


def check(compiler, yosys):
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        prepare(root)
        run, prefix = isolated(root, compiler, yosys)
        results = exercise(root, run, prefix, yosys)
        results["ram_comb_delta"] = inventory(root, run)
        results["project_state_bits"] = manifest(root, run)
        results["yosys"] = subprocess.check_output([yosys, "-V"], text=True).strip()
        return results


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("compiler", type=Path)
    cli.add_argument("yosys", type=Path)
    args = cli.parse_args()
    print(json.dumps(check(args.compiler.resolve(strict=True), args.yosys.resolve(strict=True)),
                     sort_keys=True, indent=2))
