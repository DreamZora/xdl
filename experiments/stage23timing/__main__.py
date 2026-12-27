"""Measure L0 capacity, refusal and rollback with the stage 16 inventory and probes."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import platform
from tempfile import TemporaryDirectory

from ..conv.edits.session import session
from ..n4b.scale.native import budget
from ..stage7d.measure import digest
from ..timing_scale import cases
from ..timing_scale.__main__ import check, sample, summary


def run(work, binaries, rounds):
    updates, expected, stats = cases(work, "n4b")
    samples, evidence = {}, {}
    with ExitStack() as stack:
        warm = {key: stack.enter_context(session(work, binary, True)) for key, binary in binaries.items()}
        for key, binary in binaries.items():
            reply, _, _ = sample(work, binary, warm[key], updates["base"], "edit", "warm")
            check(reply, "n4b", "candidate", "cold", "edit", stats, expected)
        for i in range(rounds):
            current = updates["edit" if i % 2 == 0 else "base"]
            failure = (*updates["failure"][:2], current[2])
            order = list(binaries)
            shift = i % len(order)
            order = order[shift:] + order[:shift]
            if (i // len(order)) % 2:
                order.reverse()
            for j, label in enumerate(("edit", "failure", "repair")):
                update = failure if label == "failure" else current
                for key in order:
                    for mode in (("warm", "cold") if (i+j) % 2 else ("cold", "warm")):
                        reply, ns, peak = sample(work, binaries[key], warm[key], update, label, mode)
                        # Both versions must already have the stage 16 detailed diagnostic.
                        found = check(reply, "n4b", "candidate", mode, label, stats, expected)
                        if found and evidence.setdefault("failure", found) != found:
                            raise ValueError("first diagnostic changed across versions or sessions")
                        samples.setdefault(f"{key}/{mode}/{label}", []).append([ns, peak])
            if (i+1) % 20 == 0 or i+1 == rounds:
                print(i+1, flush=True)
        # Outside the timers, check every binding and the complete artifact on rollback.
        for key, binary in binaries.items():
            for mode in ("warm", "cold"):
                reply, _, _ = sample(work, binary, warm[key], current, "report", mode)
                report = check(reply, "n4b", "candidate", mode, "report", stats, expected)
                if evidence.setdefault("report", report) != report:
                    raise ValueError("cold and restored reports differ")
                del reply
    return dict(inputs=stats, evidence=evidence, samples=samples)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--json", type=Path, required=True)
    cli.add_argument("--baseline", type=Path)
    cli.add_argument("--repeat", type=Path)
    cli.add_argument("--compiler", type=Path)
    cli.add_argument("--quick", action="store_true")
    args = cli.parse_args()
    if not args.baseline:
        if args.compiler or args.repeat:
            cli.error("supply --baseline for a paired measurement")
        summary(json.loads(args.json.read_text()))
        return
    budget()
    base = args.baseline.resolve(strict=True)
    binaries = dict(base=base, repeat=args.repeat.resolve(strict=True) if args.repeat else base)
    if args.compiler:
        binaries["candidate"] = args.compiler.resolve(strict=True)
    if args.json.exists() and any(args.json.samefile(p) for p in binaries.values()):
        cli.error("output would overwrite compiler")
    with TemporaryDirectory() as tmp:
        result = dict(binaries={k: digest(v) for k, v in binaries.items()},
                      host=platform.platform(), python=platform.python_version(),
                      cpus=sorted(os.sched_getaffinity(0)),
                      cases={"n4b": run(Path(tmp)/"n4b", binaries, 2 if args.quick else 101)})
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(result, sort_keys=True)+"\n")
    summary(result)


if __name__ == "__main__":
    main()
