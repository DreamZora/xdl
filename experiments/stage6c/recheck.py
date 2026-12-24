"""Repeat the four largest 6c latency increases with a second baseline control."""
import argparse
from hashlib import sha256
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

from ..orc.measure import bench, cases, stream, timed
from ..stage5.runner import Compiler
from .compare import save

# Preserve the original 7-pair runs. Only these four jobs are repeated here.
JOBS = (("Fifo2", "rtl", 16), ("Adder", "rtl", 256),
        ("Adder", "interpreter", 16), ("Counter", "interpreter", 256))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--csv", type=Path, required=True)
    args = parser.parse_args()
    base, new = (p.resolve(strict=True) for p in (args.baseline, args.compiler))
    paths = dict(baseline=base, repeat=base, candidate=new)

    def identities():
        return [sha256(path.read_bytes()).hexdigest() for path in (base, new)]

    before = identities()
    print(*before, flush=True)
    designs = {c.top: c for c in cases()}
    prepared = {job: stream(designs[job[0]], job[2]) for job in JOBS}
    for case in designs.values():
        rtl = []
        for binary in (base, new):
            with TemporaryDirectory() as tmp:
                text, _ = Compiler(binary).invoke(Path(tmp), case.source.read_text(), case.params, "sv")
                rtl.append(text)
        if rtl[0] != rtl[1]:
            raise ValueError(f"{case.top} SV changed")

    rng = Random(17)
    rows = []
    for r in range(1, 22):
        for job in rng.sample(JOBS, len(JOBS)):
            top, engine, count = job
            case = designs[top]
            for pos, version in enumerate(rng.sample(list(paths), 3), 1):
                with TemporaryDirectory() as tmp:
                    work = Path(tmp)
                    (work / "input.xdl").write_text(case.source.read_text())
                    (work / "tb.sv").write_text(bench(case))
                    cold, reuse, peak = timed(paths[version], case, engine, work, prepared[job])
                    rows.append(dict(round=r, top=top, engine=engine, repeats=count,
                                     position=pos, revision=version, cold_ms=cold,
                                     reuse_ms=reuse, total_ms=round(cold + reuse, 6), peak_kib=peak))
    if identities() != before:
        raise ValueError("compiler changed")
    save(args.csv, rows, ("top", "engine", "repeats", "revision"),
         ("cold_ms", "reuse_ms", "total_ms", "peak_kib"))


if __name__ == "__main__":
    main()
