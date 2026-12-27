"""Run from the repository root with two independently built XDL binaries."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..r8 import system
from ..r8.hardware.runner import FILES, tools
from ..stage5.runner import edit
from ..stage7d.measure import digest
from . import audit, hardware, project, verify
from .project import EVENT, HERE, PINS
from .stimulus import CASES, SAVED, Stimulus, pack, trace_digest


def firmware(work, mode, a, b, old, new):
    """Capture all 24,001 transitions, including non-rising events and the final scan."""
    archive = json.loads((HERE.parent/"r8/results.json").read_bytes())["cases"][mode]
    outputs = []
    for label, obj, compiler in [("old", a, old), ("new", b, new)]:
        path = work/f"{mode}-{label}.jsonl"
        with path.open("w") as log:
            trace = system.capture(compiler, obj.work, obj.args, record=log)
        summary = system.inspect(trace, mode)
        if {"manifest": digest(a.work/"project.json"), **summary} != archive:
            raise ValueError(f"{label} {mode} original R8 results changed")
        outputs.append(digest(path))
    if outputs[0] != outputs[1]:
        raise ValueError(f"{mode} original event traces differ")
    return dict(sha256=outputs[0], events=len(trace.external)+len(trace.rom),
                firmware=summary["firmware"], uart=summary["uart"], memory=summary["memory"])


def fault(b, new, stimulus, baseline):
    file = b.work/"lib/soc/mem/cache/CacheLine.xdl"
    text = file.read_text()
    file.write_text(edit(text, "drive dirty = valid & modified", "drive dirty = valid & modified & 0"))
    try:
        bad = stimulus.capture(b, new)
        first = next((i for i, (p, q) in enumerate(zip(baseline, bad)) if p != q), None)
        if first != 393:
            raise ValueError(f"dirty fault first difference {first}")
        diff = {k: [baseline[first][k], bad[first][k]] for k in PINS if baseline[first][k] != bad[first][k]}
        try:
            audit.inspect(stimulus, bad)
        except ValueError as error:
            if not str(error).startswith("edge 197 bridge request:"):
                raise
            return dict(first_event=first, diff=diff, failure=str(error), changed_sha256=digest(file))
        raise ValueError("dirty fault escaped")
    finally:
        file.write_text(text)


def run(base, old, new, jobs, quick):
    identity = dict(compiler_sha256=digest(new)) if quick else tools(new)
    identity["baseline_sha256"] = digest(old)
    report = dict(tools=identity, projects={}, cases={}, faults={}, hardware={}, original={})
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        tasks = {}
        for dirty in (True, False):
            work = base/("dirty" if dirty else "original")
            for mode in ("handoff", "off"):
                key = work.name+"/"+mode
                a = project.flat(work, mode, dirty)
                b = project.libraries(work/"packages", mode, a)
                exports = work/"exports"/mode
                info = verify.compare(exports, a, b, old, new)
                report["projects"][key] = info
                print(key, len(info["keys"]), "libraries,", info["instances"], "instances", flush=True)
                if not dirty:
                    report["original"][mode] = firmware(work, mode, a, b, old, new)
                    print(mode, "original R8 firmware matched", flush=True)
                    continue
                runs = []
                for case in CASES:
                    if case.mode != mode:
                        continue
                    s = Stimulus(case)
                    rows = s.capture(a, old)
                    outcome = audit.inspect(s, rows)
                    test = s.capture(b, new)
                    if rows != test or outcome != audit.inspect(s, test):
                        raise ValueError(f"{case.name} changed after migration")
                    reference = pack(PINS, rows)
                    report["cases"][case.name] = dict(**outcome, events=len(rows),
                        inputs_sha256=trace_digest(pack(EVENT, s.events)), outputs_sha256=trace_digest(reference))
                    print(case.name, outcome["after_reset"], flush=True)
                    runs.append((s, reference))
                    if case == SAVED:
                        report["faults"]["missing"] = verify.missing(b, new)
                        report["faults"]["dirty"] = fault(b, new, s, rows)
                        if s.capture(b, new) != rows:
                            raise ValueError("restored cache did not recover")
                if mode == "handoff" and not quick:
                    for target, name in FILES.items():
                        task = pool.submit(hardware.replay, base/"sim", target,
                                           exports/"flat"/name, exports/"library"/name, runs)
                        tasks[task] = target
        for task in as_completed(tasks):
            report["hardware"][tasks[task]] = task.result()
    if (identity["baseline_sha256"], identity["compiler_sha256"]) != (digest(old), digest(new)):
        raise ValueError("compiler changed during run")
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/p20/default/release/xdl"))
    cli.add_argument("--baseline", type=Path, default=Path("target/release/xdl"))
    cli.add_argument("--quick", action="store_true", help="skip Yosys and Icarus")
    cli.add_argument("--jobs", type=int, default=4)
    cli.add_argument("--rebuild", action="store_true", help="reassemble dirty.hex using LLVM")
    cli.add_argument("--save", type=Path)
    cli.add_argument("--compare", type=Path)
    args = cli.parse_args()
    with TemporaryDirectory(prefix="xdl-stage26cpu-") as tmp:
        work = Path(tmp)
        if args.rebuild:
            project.rebuild(work)
        result = run(work, args.baseline.resolve(strict=True), args.compiler.resolve(strict=True),
                     args.jobs, args.quick)
    if args.compare:
        archive = json.loads(args.compare.read_bytes())
        for key in ("projects", "cases", "original", "faults") + (() if args.quick else ("hardware",)):
            if result[key] != archive[key]:
                raise ValueError(f"{key} differ from {args.compare}")
        print("matched archive")
    if args.save:
        args.save.write_text(json.dumps(result, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
