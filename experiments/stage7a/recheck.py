"""Repeat Fifo2 terminal latency with two independent runs of the old compiler."""

import argparse
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from random import Random
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ..orc.measure import bench, cases, stream, timed
from ..stage6a.measure import measure, prepare, timed as short_task
from ..stage6a.oracle import load_cases
from ..stage6c.compare import save


def fill_probe(binaries):
    # Keep all versions on the same 3-sample task and identical trace checker.
    fifo, = (case for case in load_cases() if case.top == "Fifo2" and not case.params)
    case = replace(fifo, vectors=fifo.vectors[:3])
    files = prepare(binaries["baseline"], case)
    rng = Random(17)
    rows = []
    for r in range(1, 102):
        for pos, name in enumerate(rng.sample(list(binaries), len(binaries)), 1):
            elapsed = short_task(binaries[name], "sim", case, files, False)
            rows.append(dict(round=r, revision=name, position=pos, sim_ms=elapsed))
    # Keep controls separate from trace checks. The version query stops
    # before the front end, the empty stream after setting up the interpreter.
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "input.xum").write_text(case.source.read_text())
        (work / "vectors.jsonl").write_bytes(b"")
        for control, args in [("version_ms", ["--version"]),
                              ("empty_ms", ["input.xum", "--sim", "vectors.jsonl"])]:
            for row in rows:
                start = perf_counter_ns()
                result = subprocess.run([binaries[row["revision"]], *args], cwd=work,
                                        env={"PATH": ""}, capture_output=True, timeout=15)
                row[control] = (perf_counter_ns() - start) / 1e6
                if control == "version_ms":
                    if result.returncode or result.stderr or not result.stdout.startswith(b"xumi "):
                        raise ValueError("invalid version response")
                elif (result.returncode != 1 or result.stdout or
                      not result.stderr.startswith(b"input.xum:1:8: E_VECTOR: empty vector stream")):
                    raise ValueError("expected an empty-vector diagnostic")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--direct", type=Path, help="only probe 3-sample latency, including a direct CLI build")
    args = parser.parse_args()
    base, new = (p.resolve(strict=True) for p in (args.baseline, args.compiler))
    binaries = dict(baseline=base, repeat=base, candidate=new)
    args.out.mkdir(parents=True, exist_ok=True)
    short, long = args.out / "fifo-short.csv", args.out / "fifo-rtl.csv"
    fill = args.out / "fifo-fill.csv"
    if args.direct:
        binaries["direct"] = args.direct.resolve(strict=True)
    for path in ((fill,) if args.direct else (short, long)):
        if path.exists() and any(path.samefile(p) for p in binaries.values()):
            parser.error("output would overwrite compiler")

    def identities():
        return [sha256(path.read_bytes()).hexdigest() for path in dict.fromkeys(binaries.values())]

    before = identities()
    print(*before, flush=True)
    if args.direct:
        rows = fill_probe(binaries)
        if identities() != before:
            raise ValueError("compiler changed during measurement")
        save(fill, rows, ("revision",), ("sim_ms", "version_ms", "empty_ms"), tail=True)
        return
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
                (work / "input.xum").write_text(fifo.source.read_text())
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
