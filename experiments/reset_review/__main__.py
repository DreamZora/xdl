"""Replay the R8 restart matrix from the repository root."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..r8.hardware.runner import FILES, tools
from ..stage7d.measure import digest
from ..syntax.verify_rtl import run
from . import fixture, hardware
from .check import inspect, negative
from .fixture import CASES, IMAGES, INPUTS, PINS, Stimulus


def capture(compiler, work, args, stimulus):
    requests = "".join(json.dumps(dict(inputs=e))+"\n" for e in stimulus.events)
    (work/"trace.jsonl").write_text(requests)
    output = run(work, compiler, *args, "--events", "trace.jsonl", "--batch-size", "256", timeout=120)
    lines = output.splitlines()
    count = len(stimulus.events)
    if len(lines) != count+1 or json.loads(lines[-1]) != dict(
            status="ok", engine="interpreter", events=count, checked=0):
        raise ValueError("missing interpreter events or summary")
    rows = []
    for i, line in enumerate(lines[:-1]):
        record = json.loads(line)
        row = record["after"]
        if (record["event"] != i+1 or row.keys() != PINS.keys() or
                any(type(row[p]) is not int or not 0 <= row[p] < 1 << w for p, w in PINS.items())):
            raise ValueError(f"event {i} missing or unknown output")
        rows.append(row)
    return rows


def reference(rows):
    digits = (sum(PINS.values())+3)//4
    return [f"{int(hardware.bits(PINS,row),2):0{digits}x}" for row in rows]


def review(work, compiler, quick, jobs):
    identity = dict(compiler_sha256=digest(compiler)) if quick else tools(compiler)
    report = dict(tools=identity, hardware={}, exports={}, projects={}, cases={}, faults={})
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        tasks = {}
        for mode in IMAGES:
            base = work/mode
            args = fixture.project(base, mode)
            report["projects"][mode] = digest(base/"project.json")
            runs = []
            for case in CASES:
                if case.mode != mode:
                    continue
                stimulus = Stimulus(case)
                rows = capture(compiler, base, args, stimulus)
                outcome = inspect(stimulus, rows)
                ref = reference(rows)
                inputs = "".join(hardware.bits(INPUTS, row)+"\n" for row in stimulus.events)
                report["cases"][case.name] = dict(**outcome, events=len(rows),
                    inputs_sha256=sha256(inputs.encode()).hexdigest(),
                    outputs_sha256=sha256(("\n".join(ref)+"\n").encode()).hexdigest())
                runs.append((stimulus, ref))
                print(case.name, len(rows), "events,", outcome["dma"]["prefix_bytes"],
                      "bytes retained, UART", outcome["uart"]["bytes_hex"], flush=True)
            for target, file in FILES.items():
                key = f"{mode}/{target}"
                if quick:
                    run(base, compiler, *args, "--emit", target, "-o", file, timeout=120)
                    report["exports"][key] = digest(base/file)
                else:
                    tasks[pool.submit(hardware.replay, compiler, work, mode, target, runs)] = key
        for fault in ("store", "serial"):
            base = work/fault
            args = fixture.project(base, "off", fault)
            stimulus = Stimulus(CASES[0])
            rows = capture(compiler, base, args, stimulus)
            report["faults"][fault] = negative(stimulus, rows, fault)
            print(fault, report["faults"][fault], flush=True)
        for task in as_completed(tasks):
            record = task.result()
            report["exports"][tasks[task]] = record.pop("sha256")
            report["hardware"][tasks[task]] = record
            print(tasks[task], "replayed", flush=True)
    if digest(compiler) != identity["compiler_sha256"]:
        raise ValueError("compiler changed during run")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--quick", action="store_true", help="skip synthesis and Icarus replay")
    parser.add_argument("--rebuild", action="store_true", help="reassemble both ROMs with LLVM")
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--save", type=Path)
    parser.add_argument("--compare", type=Path, help="compare observations and export hashes")
    opts = parser.parse_args()
    with TemporaryDirectory(prefix="xumi-reset-") as folder:
        work = Path(folder)
        if opts.rebuild:
            fixture.rebuild(work)
        report = review(work, opts.compiler.resolve(strict=True), opts.quick, opts.jobs)
    if opts.compare:
        archived = json.loads(opts.compare.read_bytes())
        for key in ("projects", "cases", "faults", "exports"):
            if archived[key] != report[key]:
                raise ValueError(f"{key} changed since {opts.compare}")
        print("matched projects, traces, faults and all eight exports")
    if opts.save:
        opts.save.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
