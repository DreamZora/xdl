"""Check the two policies, frame tails, independent backpressure and injected failures."""

import argparse
from functools import cache
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from experiments.evidence_output import new_report, save_report
from experiments.stage5.runner import edit
from experiments.stage6a.oracle import vectors_text, verify_trace
from experiments.stage78lang import require
from experiments.stage91.widths.cost import FORMATS, run_xumi
from experiments.stage97.additions.routing.__main__ import hardware
from . import project

HERE = Path(__file__).resolve().parent
SHAPES = HERE.parents[1] / "stage96"
ADD = HERE.parents[1] / "stage97/additions"
REPORT = HERE / "results.json"
DUT = "pack_stream.xum"
FAULTS = {
    "rotation_without_accept": ("lib/demo/arbitrate.xum", "ready ? following : inclusive",
                                "following", (5, "winner", 2, 1)),
    "count_dropped": (DUT, "(keep & packer.ready_in)", "(arb.taken != 0)", (16, "taken", 1, 0)),
    "block_dropped": (DUT, "ready = discard | packer.ready_in", "ready = packer.ready_in",
                      (34, "taken", 1, 0)),
    "ignore_stop": (DUT, "stop = stop", "stop = 0", (5, "taken", 0, 2)),
    "pad_tail": (DUT, "drive count = slice(line.dst.data, O + C - 1, O)",
                 "drive count = line.dst.valid ? O : 0", (17, "count", 1, 8)),
    "lose_last": (DUT, "drive last = bit_at(line.dst.data, O + C)", "drive last = 0",
                  (17, "last", 1, 0)),
}


def backpressure(module):
    """Count combinational stages from the sink handshake to each source ack."""
    source, = module["ports"]["take_data"]["bits"]
    inputs = {}
    for cell in module["cells"].values():
        if cell["type"] != "$scopeinfo" and "DFF" not in cell["type"]:
            pins = cell["connections"]
            output, = pins["Y"]
            inputs[output] = [bits[0] for name, bits in pins.items() if name != "Y"]

    @cache
    def depth(bit):
        if bit == source:
            return 0
        return max((d + 1 for x in inputs.get(bit, ()) if (d := depth(x)) is not None),
                   default=None)

    return [depth(pin) for pin in module["ports"]["taken"]["bits"]]


def check(work, cmd, case, fault=None):
    sim = [*cmd, "--sim", "input.jsonl"]
    if fault is None:
        verify_trace(case, run_xumi(work, *sim, notice=False))
    else:
        n, pin, want, got = fault
        p = subprocess.run(sim, cwd=work, capture_output=True, text=True, timeout=30)
        detail = f"E_MISMATCH: sample {n} phase=after signal={pin} expected={want} actual={got} "
        require(p.returncode == 1 and len(p.stdout.splitlines()) == n-1 and detail in p.stderr,
                (detail, p.stderr))
        fault = (n, "after", pin, want, got)
    cost = {}
    for fmt, reader in FORMATS.items():
        artifact = run_xumi(work, *cmd, "--emit", fmt, notice=False)
        cost[fmt] = hardware(work, case, fmt, reader, artifact, fault)
        if fault is None:
            mapped = json.loads((work / "cells.json").read_text())["modules"][case.name]
            cost[fmt]["ack_depth"] = backpressure(mapped)
    return cost


def exercise(work, exe, i, o, p):
    case, counts = project(i, o, p)
    shutil.copytree(ADD / "routing/lib", work / "lib")
    shutil.copy(HERE / DUT, work)
    (work / "input.jsonl").write_text(vectors_text(case))
    cmd = [exe, DUT, "--library-root", "lib", "--library-root", ADD / "gear/lib",
           "--lib", SHAPES / "pipeline.xum", "--lib", SHAPES / "slot.xum"]
    for k, v in case.params.items():
        cmd += ["-P", f"{k}={v}"]
    result = dict(samples=len(case.vectors), counts=counts)
    if (i, o, p) == (3, 8, 2):
        sample = run_xumi(work, *cmd, "--sim", HERE / "demo.jsonl", notice=False)
        require(json.loads(sample.splitlines()[-1])["checked"] == 10, "demo coverage")
        result["faults"] = {}
        for name, (path, old, new, first) in FAULTS.items():
            file = work / path
            original = file.read_text()
            file.write_text(edit(original, old, new))
            check(work, cmd, case, first)
            file.write_text(original)
            result["faults"][name] = dict(sample=first[0], after=first[1],
                                          expected=first[2], actual=first[3])
    result["cost"] = check(work, cmd, case)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--write", type=new_report, metavar="NEW_FILE")
    args = parser.parse_args()
    exe = args.compiler.resolve(strict=True)
    data = {}
    for i, o in ((3, 8), (5, 7), (8, 3)):
        for p in (1, 2):
            with TemporaryDirectory() as tmp:
                result = exercise(Path(tmp), exe, i, o, p)
            key = f"{i}-{o}-p{p}"
            print(key, result["samples"], result["cost"]["v"], flush=True)
            data[key] = result
    if args.write:
        save_report(args.write, json.dumps(data, indent=2) + "\n")
    else:
        require(data == json.loads(REPORT.read_text()), "combine replay differs from results.json")


if __name__ == "__main__":
    main()
