"""Check all recovery policies against a calendar, then replay all generated circuits."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path

from xumi_tools.coverage import require
from xumi_tools.project.manifest import digest
from xumi_tools.replay import pack
from ..stage5.runner import edit
from ..stage8c import bench
from ..stage8c.hardware import FILES
from ..syntax.verify_rtl import check_language, run, yosys_read
from . import DUT, HERE, MODES, SOURCE, ledger, lines, vectors

# Each is a single edit in the same source as the production case.
FAULTS = {
    "forget_commit": (1, "let keep_commit = visible & (committed | apply_now)",
                      "let keep_commit = visible & !lost & (committed | apply_now)"),
    "report_idle_early": (2, "drive safe = idle & freeze", "drive safe = !request & freeze"),
    "retry_unknown": (2, "open_slot & !release_slot & (lost | unknown_result)", "open_slot & lost"),
    "automatic_abandon": (3, "unknown_result & give_up & !lost", "unknown_result & !lost"),
    "skip_effect": (1, "next effects = apply_now ?", "next effects = (apply_now & !give_up) ?"),
}
def circuit(work, command, fmt, samples, mode):
    file = FILES[fmt]
    run(work, *command, "--emit", fmt, "-o", file)
    if fmt in ("sv", "v"):
        check_language(work, fmt)
        load, raw = f"{yosys_read(fmt)}; proc", file
    else:
        load, raw = f"read_rtlil {file}", "raw.v"
    run(work, "yosys", "-qp", f"{load}; hierarchy -check -top Recovery; check -assert; "
        "write_verilog -noattr raw.v; synth -top Recovery; check -assert; scc -expect 0; "
        "write_verilog -noattr synth.v")
    warmup = []
    for path in (raw, "synth.v"):
        run(work, "iverilog", "-g2012" if path.endswith(".sv") else "-g2001",
            "-s", "tb", "-o", "bench", path, "bench.v")
        trace = run(work, "vvp", "bench").splitlines()
        require(trace.pop() == "PASS" and len(trace) == len(samples), f"incomplete {fmt} replay")
        warmup.append(trace[0])
        # A constant-zero flag in MODE=1 can be folded before the first reset.
        initial = samples[0]
        if path == "synth.v" and mode == 1:
            initial = initial[:-2] + "0" + initial[-1]
        require(trace[0] == initial, f"{fmt} {path} changed initial state")
        for event, (got, want) in enumerate(zip(trace[1:], samples[1:], strict=True), 2):
            require(got == want, f"{fmt} {path} event {event}: got {got}, expected {want}")
    return dict(raw=digest(work/file), synthesized=digest(work/"synth.v"), warmup=warmup)


def trial(root, compiler, mode, fault=None):
    work = root/(fault or MODES[mode])
    work.mkdir()
    events, losses = vectors(mode)
    code = SOURCE.read_text()
    if fault:
        code = edit(code, *FAULTS[fault][1:])
    (work/SOURCE.name).write_text(code)
    data = [dict(inputs=i) if fault or not o else dict(inputs=i, expect=o) for i, o in events]
    (work/"events.jsonl").write_text(lines(data))
    command = [compiler, SOURCE.name, "-P", f"MODE={mode}"]
    text = run(work, *command, "--events", "events.jsonl", "--batch-size", "47")
    rows = [json.loads(line) for line in text.splitlines()]
    require(rows.pop() == dict(status="ok", engine="interpreter", events=len(events),
                               checked=0 if fault else len(events)-1), "interpreter coverage")
    require([r["event"] for r in rows] == list(range(1, len(events)+1)), "event numbers")
    observed = [r["after"] for r in rows]
    errors = [index for index, ((_, want), got) in enumerate(zip(events, observed, strict=True), 1)
              if want is not None and got != want]
    require(bool(errors) == bool(fault), f"unexpected mismatches {fault}: {errors[:3]}")
    samples = [pack(row, DUT.outputs, True) for row in observed]
    bench.prepare(work, DUT, events)
    files = {fmt: circuit(work, command, fmt, samples, mode) for fmt in FILES}
    result = dict(mode=mode, events=len(rows), samples=sha256(lines(observed).encode()).hexdigest(),
                  inputs=sha256(lines(i for i, _ in events).encode()).hexdigest(),
                  source=digest(work/SOURCE.name), hardware=files, warmup=samples[0])
    if errors:
        n = errors[0]
        first = dict(event=n, expected=events[n-1][1], actual=observed[n-1])
        return result | dict(first=first, differences=len(errors))
    tickets, stats = ledger(events, observed)
    (work/"tickets.jsonl").write_text(lines(tickets))
    return result | dict(losses=losses, stats=stats, tickets=digest(work/"tickets.jsonl"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    args.out.mkdir(parents=True)
    with ThreadPoolExecutor(3) as pool:
        runs = {name: pool.submit(trial, args.out, compiler, mode) for mode, name in MODES.items()}
        runs.update({name: pool.submit(trial, args.out, compiler, fields[0], name)
                     for name, fields in FAULTS.items()})
        report = {k: task.result() for k, task in runs.items()}
    for name, result in report.items():
        print(name, result.get("stats", result.get("first")))
    (args.out/"results.json").write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")
    if args.compare:
        require(report == json.loads((HERE/"results.json").read_text()), "recovery archive changed")


if __name__ == "__main__":
    main()
