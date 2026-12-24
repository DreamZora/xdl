"""Check the long Counter result with regular files instead of a live pipe."""
from pathlib import Path
import argparse
from random import Random
from resource import getrusage, RUSAGE_CHILDREN
import signal
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from experiments.orc.measure import cases, compare, completion, stream
from experiments.stage6c.compare import save


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--baseline", type=Path, required=True)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--csv", type=Path, required=True)
    args = cli.parse_args()
    compilers = dict(baseline=args.baseline, repeat=args.baseline, candidate=args.compiler)
    case, = (c for c in cases() if c.top == "Counter")
    inputs, expected = stream(case, 256)
    lines = expected + [completion("interpreter", len(expected))]

    def expired(*_):
        raise TimeoutError("Counter replay stalled")

    rng = Random(17)
    rows = []
    with TemporaryDirectory() as tmp:
        source, result = Path(tmp) / "input.jsonl", Path(tmp) / "output.jsonl"
        source.write_bytes(b"".join(inputs["jsonl"]))
        for r in range(1, 22):
            for pos, version in enumerate(rng.sample(list(compilers), 3), 1):
                with result.open("wb") as output:
                    # A timeout on Popen.wait() polls with exponential backoff
                    # and can round a 60 ms run up to the next polling interval.
                    previous = signal.signal(signal.SIGALRM, expired)
                    signal.alarm(30)
                    try:
                        before = getrusage(RUSAGE_CHILDREN)
                        start = perf_counter_ns()
                        subprocess.run([compilers[version], case.source, "--sim", source],
                                       stdout=output, check=True)
                        elapsed = perf_counter_ns() - start
                        after = getrusage(RUSAGE_CHILDREN)
                    finally:
                        signal.alarm(0)
                        signal.signal(signal.SIGALRM, previous)
                compare(result.read_bytes(), lines, 1)
                rows.append(dict(round=r, position=pos, revision=version,
                                 wall_ms=elapsed / 1e6,
                                 user_ms=round((after.ru_utime - before.ru_utime) * 1000, 3),
                                 sys_ms=round((after.ru_stime - before.ru_stime) * 1000, 3)))
    save(args.csv, rows, ("revision",), ("wall_ms", "user_ms", "sys_ms"))


if __name__ == "__main__":
    main()
