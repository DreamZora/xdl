"""Reproduce the shared crossing calendar, error locations and hardware fault traces."""
import argparse
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from experiments.stage5.runner import edit
from experiments.stage7a.runner import invoke, success
from experiments.stage8c import FORMATS, ROOT, bench, hardware
from experiments.stage8c.simulation import EVENT, FIFO, INVALID, project, refusal, simulate, trace
from experiments.stage8c.structure import require
from experiments.syntax.verify_rtl import run

from . import synchronizers
from .masking import reset_mask
from .schedules import drained, shared


def reject(work, exe):
    results = {}
    for name in ("missing_send", "split_reset", "wrong_accept", "bypass", "same_clock"):
        design, file, code, *changes = INVALID[name]
        cmd = project(work, exe, design, file, *changes)
        errors = {refusal(invoke(work, cmd, "--emit", fmt), code) for fmt in FORMATS}
        require(len(errors) == 1, (name, errors))
        results[name] = errors.pop()
    return results


def build(work, cmd, design, events, fault=None):
    ir = json.loads(success(invoke(work, cmd, "--emit", "ir")))
    bench.prepare(work, design, events)
    result = {}
    for fmt, file in hardware.FILES.items():
        success(invoke(work, cmd, "--emit", fmt, "-o", file))
        hardware.replay(work, design, events, fmt, fault)
        if not fault:
            result[fmt] = {
                name: synchronizers.check(ir, json.loads((work / f"{name}.json").read_text())["modules"])
                for name in ("raw", "mapped")
            }
    return ir, result


def duplicate_witness(work, cmd, events, first):
    # Look beyond the first wrong valid to count the repeated transaction.
    inputs = "".join(json.dumps(dict(inputs=pins)) + "\n" for pins, _ in events[:82])
    (work / "inputs.jsonl").write_text(inputs)
    lines = success(invoke(work, cmd, "--events", "inputs.jsonl")).splitlines()
    got = [json.loads(line)["after"] for line in lines[:-1]]
    require(len(got) == 82, "incomplete second delivery")
    for pin, ready, clock, expected in (
        ("valid_in", "ready_in", "clk_src", [34]),
        ("ready_out", "valid_out", "clk_dst", [62, 82]),
    ):
        actual = [i + 1 for i, (pins, _) in enumerate(events[:82])
                  if pins[clock] and pins[pin] and got[i - 1][ready]]
        require(actual == expected, (pin, actual))

    # Capture just the failing prefix for replay without a project or package cache.
    req = dict(version=1, top=cmd[1], events="prefix.jsonl", capture=True)
    rows = (work / "events.jsonl").read_text().splitlines()
    (work / "prefix.jsonl").write_text("\n".join(rows[:first[0]]) + "\n")
    proc = subprocess.run([cmd[0], "--session-v1"], input=json.dumps(req)+"\n", text=True,
                          capture_output=True, cwd=work, timeout=20)
    record = json.loads(proc.stdout)
    fault = record["diagnostic"]["event"]
    require(proc.returncode == 1 and tuple(fault[key] for key in
            ("index", "signal", "expected", "actual")) == first, "missing counterexample")
    bundle = work / "duplicate.json"
    bundle.write_text(json.dumps(record["bundle"], separators=(",", ":")) + "\n")
    with TemporaryDirectory() as empty:
        reproduced = json.loads(run(empty, cmd[0], "--replay-bundle", bundle))
        require(reproduced["reproduced"] and reproduced["diagnostic"] == record["diagnostic"],
                "bad empty-directory replay")


def source_faults(work, design, events, cmd):
    results = {}
    file = work / cmd[1]
    source = file.read_text()
    variants = [
        ("drop", "send link(valid_in)", "send link(0)", (34, "ready_in", 0, 1)),
        ("duplicate", "accept link(ready_out)", "accept link(0)", (62, "valid_out", 0, 1)),
        ("no_hold", "accept link(ready_out)", "accept link(1)", (142, "valid_out", 1, 0)),
    ] if design == EVENT else [
        ("payload", "valid_in, data_in", "valid_in, data_in ^ 1", (52, "data_out", 13, 12)),
    ]
    for name, old, new, first in variants:
        file.write_text(edit(source, old, new))
        diagnostic = simulate(work, cmd, design, events, first)
        build(work, cmd, design, events, first)
        if name == "duplicate":
            duplicate_witness(work, cmd, events, first)
            diagnostic.update(accepted=[34], delivered=[62, 82])
        file.write_text(source)
        trace(invoke(work, cmd, "--events", "events.jsonl"), design, events, False, None)
        results[name] = diagnostic
    return results


def inspect_sv(work, ir, text, error):
    (work / "altered.sv").write_text(text)
    run(work, "yosys", "-q", "-p",
        "read_verilog -sv altered.sv; proc; check -assert; write_json altered.json")
    modules = json.loads((work / "altered.json").read_text())["modules"]
    try:
        synchronizers.check(ir, modules)
    except ValueError as exc:
        if not error or error not in str(exc):
            raise
        return str(exc)
    require(error is None, f"missed fault: {error}")
    return None


def simulate_sv(work, design, events):
    bench.prepare(work, design, events)
    run(work, "iverilog", "-g2012", "-s", "tb", "-o", "mutant", "altered.sv", "bench.v")
    output = run(work, "vvp", "mutant")
    return output.splitlines()[:-1], bench.compare(design, events, output)


def sv_faults(work, ir, clean, events):
    """One case passes simulation; another passes the structural check."""
    delayed = """reg delayed;
    always @(posedge clk_dst or posedge xumi$dst$reset)
        if (xumi$dst$reset) delayed <= 0;
        else delayed <= link$valid;
    assign valid_out = delayed;"""
    variants = [
        ("early", "link$req_sync != link$ack", "xumi$link$req_sync$meta != link$ack",
         "first stage has 2 loads", (42, "valid_out", 0, 1)),
        ("late", "assign valid_out = link$valid;", delayed, None, (52, "valid_out", 1, 0)),
        ("unmarked", '(* ASYNC_REG = "TRUE" *) reg link$req_sync;', "reg link$req_sync;",
         "missing ASYNC_REG", None),
        ("bypass", "link$req_sync <= xumi$link$req_sync$meta;", "link$req_sync <= link$req;",
         "link$req_sync[0]", (42, "valid_out", 0, 1)),
    ]
    results = {}
    for name, old, new, error, expected in variants:
        structural = inspect_sv(work, ir, edit(clean, old, new), error)
        _, diff = simulate_sv(work, EVENT, events)
        require(diff == expected, (name, expected, diff))
        results[name] = dict(structural=structural, first=diff)
    return results


def reset_faults(work, ir, clean):
    design = SimpleNamespace(top=EVENT.top, name=EVENT.name,
                             inputs=EVENT.inputs | {"local_n": 1}, outputs=EVENT.outputs)
    probe = edit(clean, "input wire rst_n,", "input wire local_n, input wire rst_n,")
    report = {}
    for side in ("none", "src", "dst"):
        text, error = probe, None
        if side != "none":
            key = f"xumi${side}$release"
            block = f"always @(posedge clk_{side} or negedge rst_n) begin\n        if (!rst_n) {key}"
            text = edit(probe, block, "wire one_n = rst_n & local_n;\n    " +
                        block.replace("rst_n", "one_n"))
            error = key
        structural = inspect_sv(work, ir, text, error)
        record = {"structural": structural}
        for n in (1, 2):
            rows = drained(n)
            output, diff = simulate_sv(work, design, rows)
            first = {"none": None, "src": 36, "dst": 41}[side]
            expected = None if first is None else (first + 21 * (n-1), "ready_in", 1, 0)
            require(diff == expected, (side, n, expected, diff))
            # Only count an actual receiving edge with ready and the *previous*
            # valid pin. Ready deassertion by itself is not a duplicate.
            deliveries = [i+1 for i, (pins, _) in enumerate(rows)
                          if pins["clk_dst"] and pins["ready_out"] and output[i-1][1] == "1"]
            expected = [25, 46] if n == 2 else [25] if side == "none" else [25, 50]
            require(deliveries == expected, (side, n, expected, deliveries))
            record[str(n)] = dict(events=len(rows), first=diff, deliveries=deliveries)
        report[side] = record
    return report


def run_design(work, exe, design):
    work.mkdir()
    events, counts = shared(design)
    changes = ("event.xum", ("falling(clk_dst)", "rising(clk_dst)")) if design == EVENT else ()
    cmd = project(work, exe, design, *changes)
    checked = simulate(work, cmd, design, events)
    faults = source_faults(work, design, events, cmd)
    ir, pairs = build(work, cmd, design, events)
    result = dict(events=len(events), counts=counts, pairs=pairs, source_faults=faults,
                  power_on_unknown_bits=checked["initial_unknown_bits"])
    if design == EVENT:
        clean = (work / "dut.sv").read_text()
        with TemporaryDirectory() as tmp:
            result["rtl_faults"] = sv_faults(Path(tmp), ir, clean, events)
            result["local_reset"] = reset_faults(Path(tmp), ir, clean)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT / "target/release/xumi")
    parser.add_argument("--out", type=Path, help="new directory for inputs and replay bundle")
    args = parser.parse_args()
    exe = args.compiler.resolve(strict=True)
    with TemporaryDirectory() as tmp:
        work = args.out.resolve() if args.out else Path(tmp)
        if args.out:
            work.mkdir(parents=True)
        result = {"rejected": reject(work, exe), "masking": reset_mask(work, exe)}
        for d in (EVENT, FIFO):
            result[d.name] = run_design(work / d.name, exe, d)
        print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
