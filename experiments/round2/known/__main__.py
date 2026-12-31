"""Compare default and masked event output from the same frozen hardware."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import statistics
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
from time import perf_counter_ns

from ...stage8b.simulation.trace import stimuli
from .fixtures import check_faults, coverage, mixed, sources, storage
from .observe import observe, references


def pipe_copy(payload):
    """Replay only the captured bytes through a new pipe, without a simulator."""
    r, w = os.pipe()
    with os.fdopen(r, "rb") as reader, os.fdopen(w, "wb") as writer:
        def send():
            with writer:
                writer.write(payload)

        thread = Thread(target=send)
        start = perf_counter_ns()
        thread.start()
        data = reader.read()
        thread.join()
        elapsed = perf_counter_ns() - start
    if payload != data:
        raise ValueError("damaged replayed bytes")
    return elapsed


def paired(work, cmd, ref, widths, pairs):
    captures = {}
    samples = []
    for i in range(pairs):
        order = ("plain", "bits") if i % 2 == 0 else ("bits", "plain")
        pair = dict(first=order[0])
        for kind in order:
            masked = kind == "bits"
            args = [*cmd, "--known-bits"] if masked else cmd
            start = perf_counter_ns()
            run = subprocess.run(args, cwd=work, capture_output=True, timeout=120, check=True)
            received = perf_counter_ns()
            diff = observe(run.stdout, ref, widths, masked)
            checked = perf_counter_ns()
            if diff or run.stderr:
                raise ValueError(f"{kind}: {diff!r}, stderr={run.stderr[:500]}")
            if captures.setdefault(kind, run.stdout) != run.stdout:
                raise ValueError(f"{kind}: output changed between rounds")
            pair[kind] = dict(cli_ns=received - start, check_ns=checked - received,
                              checked_ns=checked - start, pipe_ns=pipe_copy(run.stdout))
        samples.append(pair)
    return captures, samples


def run_case(work, binary, fixture, pairs):
    cmd, rows, widths = fixture(work, binary)
    ref = references(rows, widths)
    payload = stimuli(rows).encode()
    (work / "events.jsonl").write_bytes(payload)
    cmd += ["--events", "events.jsonl", "--batch-size", "31"]
    initial = sources(work)
    captures, samples = paired(work, cmd, ref, widths, pairs)
    if sources(work) != initial or (work / "events.jsonl").read_bytes() != payload:
        raise ValueError("inputs changed")
    return dict(args=cmd[1:], sources=initial, events=len(ref), unscored=ref.count(None),
                widths=widths, words=coverage(ref, widths), input_sha256=sha256(payload).hexdigest(),
                reference_sha256=sha256(json.dumps(ref, sort_keys=True).encode()).hexdigest(),
                outputs={k: dict(size=len(v), sha256=sha256(v).hexdigest())
                         for k, v in captures.items()},
                faults=check_faults(fixture.__name__, captures, ref, widths), samples=samples)


def summary(report):
    for name, case in report["cases"].items():
        print(name, case["words"], len(case["samples"]), "pairs")
        for kind, output in case["outputs"].items():
            print(kind, output["size"], "bytes, P50/P95 ms")
            for key in ("cli_ns", "check_ns", "checked_ns", "pipe_ns"):
                times = sorted(r[kind][key] for r in case["samples"])
                p95 = times[(95 * len(times) - 1) // 100]
                print(key, f"{statistics.median(times)/1e6:.3f}", f"{p95/1e6:.3f}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--json", type=Path)
    output.add_argument("--summary", type=Path)
    args = parser.parse_args()
    if args.summary:
        summary(json.loads(args.summary.read_text()))
        return
    binary = args.compiler.resolve(strict=True)
    if args.json and args.json.resolve() == binary:
        parser.error("report cannot overwrite compiler")
    info = Path("/proc/cpuinfo")
    cpu = next((line.split(":", 1)[1].strip() for line in info.read_text().splitlines()
                if line.startswith("model name")), "") if info.is_file() else platform.processor()
    report = dict(quick=args.quick, cpu=cpu, kernel=platform.release(), python=platform.python_version(),
                  cpu_count=os.cpu_count(), compiler_sha256=sha256(binary.read_bytes()).hexdigest(),
                  load_start=os.getloadavg(), cases={})
    for fixture, rounds in ((storage, 101), (mixed, 101)):
        with TemporaryDirectory() as tmp:
            item = run_case(Path(tmp), binary, fixture, 1 if args.quick else rounds)
        report["cases"][fixture.__name__] = item
    report["load_end"] = os.getloadavg()
    if sha256(binary.read_bytes()).hexdigest() != report["compiler_sha256"]:
        raise ValueError("compiler changed")
    if args.json:
        args.json.write_text(json.dumps(report, indent=2) + "\n")
    summary(report)


if __name__ == "__main__":
    main()
