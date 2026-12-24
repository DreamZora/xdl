"""Repeat Fifo2 terminal latency with two independent runs of the old compiler."""

import argparse
from hashlib import sha256
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

from ..orc.measure import bench, cases, stream, timed
from ..stage6a.measure import measure
from ..stage6c.compare import save


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    base, new = (p.resolve(strict=True) for p in (args.baseline, args.compiler))
    binaries = dict(baseline=base, repeat=base, candidate=new)
    args.out.mkdir(parents=True, exist_ok=True)
    short, long = args.out / "fifo-short.csv", args.out / "fifo-rtl.csv"
    for path in (short, long):
        if path.exists() and any(path.samefile(p) for p in (base, new)):
            parser.error("output would overwrite compiler")

    def identities():
        return [sha256(path.read_bytes()).hexdigest() for path in (base, new)]

    before = identities()
    print(*before, flush=True)
    rng = Random(7)
    runs = {name: measure(path, 101) for name, path in binaries.items()}
    rows = []
    for _ in range(404):
        workload = None
        for pos, name in enumerate(rng.sample(list(runs), 3), 1):
            row = next(runs[name])
            current = tuple(row[k] for k in ("round", "scenario", "first", "samples"))
            if workload is not None and workload != current:
                raise ValueError("unpaired short tasks")
            workload = current
            rows.append(dict(row, revision=name, revision_position=pos))
    if any(next(run, None) is not None for run in runs.values()):
        raise ValueError("extra short task")

    # The 1x replay includes a different testbench and a separate cold start.
    fifo, = (case for case in cases() if case.top == "Fifo2")
    prepared = stream(fifo, 1)
    replay = []
    for r in range(1, 22):
        for pos, name in enumerate(rng.sample(list(binaries), 3), 1):
            with TemporaryDirectory() as tmp:
                work = Path(tmp)
                (work / "input.xdl").write_text(fifo.source.read_text())
                (work / "tb.sv").write_text(bench(fifo))
                cold, reuse, peak = timed(binaries[name], fifo, "rtl", work, prepared)
                replay.append(dict(round=r, revision=name, position=pos, cold_ms=cold,
                                   reuse_ms=reuse, total_ms=round(cold + reuse, 6), peak_kib=peak))
    if identities() != before:
        raise ValueError("compiler changed during measurement")
    save(short, rows, ("scenario", "revision"), ("sim_ms", "rtl_ms"), tail=True)
    save(long, replay, ("revision",), ("cold_ms", "reuse_ms", "total_ms", "peak_kib"))


if __name__ == "__main__":
    main()
