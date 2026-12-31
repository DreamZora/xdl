"""Compare synchronous R×1 maps against each physical write and independent read traces."""
import argparse
import json
import os
from pathlib import Path
import re

from experiments.stage33b.__main__ import run
from experiments.stage36a.oracle import require
from experiments.stage101.devices.boot import count
from experiments.verified_system.check import cells
from . import oracle, pins


ROOT = Path(__file__).resolve().parents[1]
SHARE = Path(os.environ.get("XUMI_ICE_ROOT", "/usr"), "share").resolve()
MODEL = SHARE / "yosys/ice40/cells_sim.v"


def compile_design(work, compiler, readers, policy, rows, standard):
    root = ROOT / "lib"
    source = (ROOT / "bank.xum").read_text()
    if standard:
        root = standard
        source = source.replace("import trial.memory", "import std.memory")
    (work/"bank.xum").write_text(source)
    (work/"sim.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    cmd = [compiler, "bank.xum", "--library-root", root, "-P", "D=256", "-P", "W=16",
           "-P", f"R={readers}", "-P", f"POLICY={policy}"]
    trace = run(work, *cmd, "--sim", "sim.jsonl").splitlines()
    require(json.loads(trace.pop()) == dict(engine="interpreter", status="ok",
                                           samples=len(rows), checked=len(rows)), "Xumi replay")
    require(len(trace) == len(rows), "missing samples")
    run(work, *cmd, "--emit", "rtlil", "-o", "bank.il")
    if readers == 2 and policy == 1:
        run(work, *cmd, "--emit", "gates", "-o", "gates.il")


def map_design(work, source, target, rows, readers):
    run(work, "yosys", "-qp", f"read_rtlil {source}.il; synth_ice40 -top bank -device hx "
        f"-json {target}.json; check -assert; write_verilog -noattr {target}.v")
    mapped = count(cells(work/(target+".json"), "bank"))
    observed = pins.simulate(work, target, MODEL, rows, readers, dict(mapped, bank=1))
    return dict(cells=mapped, observations=observed)


def timing(work):
    data = json.loads((work/"timing.json").read_text())
    clock, = data["fmax"].values()
    require(clock["achieved"] >= clock["constraint"] == 25, clock)
    maxima = {}
    for path in data["critical_paths"]:
        delay = sum(arc["delay"] for arc in path["path"])
        if path["from"] == path["to"] and path["from"].startswith("posedge "):
            require(abs(delay - 1000 / clock["achieved"]) < .01, path)
            maxima["internal"] = round(delay, 3)
        elif path["from"] == "<async>":
            maxima["input"] = round(delay, 3)
        elif path["to"] == "<async>":
            maxima["output"] = round(delay, 3)
    require(set(maxima) == {"internal", "input", "output"}, maxima)
    return dict(clock_MHz=round(clock["achieved"], 3), critical_ns=maxima)


def exercise(work, compiler, readers, policy, standard):
    work.mkdir()
    rows, counts = oracle.reference(readers, policy)
    compile_design(work, compiler, readers, policy, rows, standard)
    io = pins.prepare(work, rows, readers)
    result = dict(stimulus=counts, mapped=map_design(work, "bank", "mapped", rows, readers))
    require(result["mapped"]["cells"]["SB_RAM40_4K"] == readers, "expected one block per reader")
    launcher = []
    if SHARE != Path("/usr/share"):
        launcher = ["bwrap", "--ro-bind", "/", "/", "--bind", work, work,
                    "--ro-bind", SHARE, "/usr/share"]
    command = [*launcher, "nextpnr-ice40", "--hx8k", "--package", "ct256", "--pcf", "bank.pcf",
               "--threads", "1", "--seed", "41", "--placer", "heap", "--router", "router1",
               "--freq", "25"]
    run(work, *command, "--json", "mapped.json", "--report", "timing.json",
        "--write", "routed.json", "--asc", "pins.asc", log="route.log")
    placed = cells(work/"routed.json", "top")
    physical = count(placed)
    require(physical["ICESTORM_RAM"] == readers and physical["SB_IO"] == io, physical)
    sites = [cell["attributes"]["NEXTPNR_BEL"] for _, cell in sorted(placed.items())
             if cell["type"] == "ICESTORM_RAM"]
    run(work, "yosys", "-qp", "read_json routed.json; rename top bank; write_verilog -noattr routed.v")
    model = dict(physical, SB_RAM40_4K=readers, bank=1)
    observations = pins.simulate(work, "routed", MODEL, rows, readers, model)
    result["routed"] = dict(cells=physical, sites=sites, observations=observations, **timing(work))
    tiles = pins.unpack(work, sites)
    chip = pins.simulate(work, "chip", MODEL, rows, readers, {"SB_RAM40_4K": readers}, tiles)
    require(chip["tile_writes"] == readers*counts["writes"]
            and chip["writes_at_reset"] == readers*2, chip)
    result["readback"] = chip
    if readers == 2 and policy == 1:
        gate = map_design(work, "gates", "gates", rows, readers)
        require(not gate["cells"]["SB_RAM40_4K"], "gate graph has a RAM block")
        run(work, *command, "--json", "gates.json", "--asc", "gates.asc",
            log="capacity.log", status=255)
        log = (work/"capacity.log").read_text()
        needed = int(re.search(r"ICESTORM_LC:\s+(\d+)/\s+7680", log)[1])
        require(needed > 7680 and "no BELs remaining to implement cell type 'ICESTORM_LC'" in log
                and not (work/"gates.asc").exists(), "unexplained placement refusal")
        result["gates"] = dict(gate, required_lc=needed, available_lc=7680)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--standard", type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True)
    exe = args.compiler.resolve(strict=True)
    std = args.standard.resolve(strict=True) if args.standard else None
    result = {}
    for r, p in ((1, 1), (1, 2), (2, 2), (2, 1)):
        name = f"r{r}_policy{p}"
        result[name] = exercise(out/name, exe, r, p, std)
        print(name, result[name]["routed"], result[name]["readback"], flush=True)
    (out/"results.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
