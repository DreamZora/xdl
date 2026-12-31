"""Rebuild and check all 16 native mappings, keeping diagnostic probes separate."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import mkdtemp

from . import CASES, HERE, SOCKET, compare, expected, require, variant
from .audit import check

READ = dict(sv="read_verilog -sv source", v="read_verilog source",
            rtlil="read_rtlil source", gates="read_rtlil source")
SYNTH = "synth_ice40 -device hx -top Ram"
STEPS = dict(early=" -run begin:coarse; memory_collect; write_json early.json",
             coarse=" -run begin:map_ram; write_json coarse.json",
             mapped=" -json mapped.json; check -assert; write_verilog -noattr mapped.v")


def digest(p):
    return sha256(p.read_bytes()).hexdigest()


def run(work, *command):
    p = subprocess.run(command, cwd=work, text=True, capture_output=True, timeout=240)
    require(not p.returncode and not p.stderr, f"{work}: {command[0]}: {p.stderr[-700:]} {p.stdout[-200:]}")
    return p.stdout


def prepare(work, compiler, mode, writes, fmt):
    (work/"Ram.xum").write_text(variant(mode, writes))
    shutil.copyfile(SOCKET/"data.hex", work/"data.hex")
    args = [compiler, "Ram.xum", "--image", "DATA=data.hex"]
    (work/"source").write_text(run(work, *args, "--emit", fmt))
    if fmt in ("sv", "v"):
        run(work, "iverilog", "-g2012" if fmt == "sv" else "-g2001", "-tnull", "source")
    (work/"netmap.json").write_text(run(work, *args, "--emit", "netmap"))
    meta = json.loads((work/"netmap.json").read_bytes())
    require(meta["images"] == {"DATA": digest(work/"data.hex")} and
            meta["outputs"][fmt]["sha256"] == digest(work/"source"), "unverified image or output")
    with (work/"stimulus.txt").open("w") as stim, (work/"tests.jsonl").open("w") as checks:
        for cycle, (pins, before, after) in enumerate(expected(mode, writes), 1):
            print(*(f"{v:x}" for v in pins.values()), file=stim)
            row = dict(inputs=pins, expect=dict(q=after))
            if before is not None:
                row["before"] = dict(q=before)
            print(json.dumps(row), file=checks)
    sim = run(work, *args, "--sim", "tests.jsonl", "--batch-size", "67")
    require(json.loads(sim.splitlines()[-1]) == dict(status="ok", engine="interpreter",
                                                    samples=cycle, checked=cycle), "incomplete samples")


def map_design(work, fmt):
    for stage, tail in STEPS.items():
        script = READ[fmt]+"; "+SYNTH+tail
        (work/(stage+".ys")).write_text(script+"\n")
        log = run(work, "yosys", "-Q", "-T", "-p", script)
        (work/(stage+".log")).write_text(log)
    return log


def simulate(work, model):
    run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", model, "mapped.v", SOCKET/"bench.sv")
    trace = run(work, "vvp", "sim")
    (work/"pins.txt").write_text(trace)
    return trace


def control(root, model):
    """Force a second read consumer, retaining all other code and the same write port."""
    work = root/"control"
    work.mkdir()
    base = root/"new-whole-sv"
    original = (base/"source").read_text()
    old = "(xumi$cells$ram$write && xumi$cells$ram$ra == xumi$cells$ram$wa) ? xumi$cells$ram$data :"
    new = ("(xumi$cells$ram$ra == xumi$cells$ram$wa) ? "
           "((xumi$cells$ram$data & {16{xumi$cells$ram$write}}) | "
           "(xumi$cells$ram$word & ~{16{xumi$cells$ram$write}})) :")
    require(original.count(old) == 1, "missing forwarding expression")
    (work/"source").write_text(original.replace(old, new))
    shutil.copyfile(base/"stimulus.txt", work/"stimulus.txt")
    log = map_design(work, "sv")
    row = check(work, "new", "whole", "expanded", log)
    row["simulation"] = compare(simulate(work, model), "new", "whole")
    run(work, "iverilog", "-g2012", "-s", "compare_bit", "-o", "probe", HERE/"control.sv")
    probe = run(work, "vvp", "probe").strip()
    require(probe == "matched 16 inputs, at 1x11 direct=1 expanded=x", "wrong structural control")
    row["lane_probe"] = probe
    row["sha256"] = hashes(work)
    return row


def hashes(work):
    return {f: digest(work/f) for f in ("source", "mapped.ys", "mapped.v", "stimulus.txt", "pins.txt")}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--model", type=Path)
    cli.add_argument("--jobs", type=int, choices=range(1, 9), default=3)
    cli.add_argument("--compare", action="store_true")
    options = cli.parse_args()
    compiler = options.compiler.resolve(strict=True)
    tools = {"xumi": compiler, **{n: Path(shutil.which(n)).resolve() for n in
                               ("iverilog", "vvp", "yosys", "yosys-abc")}}
    model_dir = tools["yosys"].parents[1]/"share/yosys/ice40"
    model = (options.model or (model_dir/"cells_sim.v")).resolve(strict=True)
    tools.update(model=model, library=model_dir/"brams.txt", mapper=model_dir/"brams_map.v")
    parent = Path("target/stage36c")
    parent.mkdir(parents=True, exist_ok=True)
    root = Path(mkdtemp(dir=parent, prefix="run-")).resolve()
    print(root, flush=True)
    files = tools | {"control.sv": HERE/"control.sv"} | {k: SOCKET/k for k in ("Ram.xum", "data.hex", "bench.sv")}
    inputs = {n: digest(p) for n, p in files.items()}
    require(run(root, "yosys", "-V").startswith("Yosys 0.52 "), "unexpected Yosys version")

    def execute(case):
        mode, writes, fmt = case
        label = "-".join(case)
        work = root/label
        work.mkdir()
        prepare(work, compiler, *case)
        row = check(work, mode, writes, fmt, map_design(work, fmt))
        row["simulation"] = compare(simulate(work, model), mode, writes)
        row["sha256"] = hashes(work)
        (work/"row.json").write_text(json.dumps(row, indent=2, sort_keys=True)+"\n")
        print(label, row["cells"], flush=True)
        return label, row

    with ThreadPoolExecutor(max_workers=options.jobs) as pool:
        cases = dict(pool.map(execute, CASES))
    result = dict(inputs=inputs, cases=cases, control=control(root, model))
    require(all(digest(p) == inputs[n] for n, p in files.items()), "inputs changed during run")
    target = root/"results.json"
    target.write_text(json.dumps(result, indent=2, sort_keys=True)+"\n")
    if options.compare:
        require((HERE/"results.json").read_bytes() == target.read_bytes(), "different results or tools")
    print(target)


if __name__ == "__main__":
    main()
