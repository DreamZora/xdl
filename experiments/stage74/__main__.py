"""Collect paired stage 74 replays. Use --check DIRECTORY to verify the archive."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import gzip
import json
import os
from pathlib import Path
import platform
from tempfile import TemporaryDirectory

from ..stage7d.measure import digest, version
from . import fixtures, sample, fault, order


def collect(j, cpus, programs, rounds, out):
    os.sched_setaffinity(0, {cpus[j]})
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        for i, (name, case, opts, meta, want, one) in enumerate(fixtures(work, programs["base"][0])):
            if i % len(cpus) != j:
                continue
            data = dict(input=meta, samples=[], cpu=cpus[j])
            for compiler, _ in programs.values():
                error = fault(work, [compiler, *opts], case["events"])
                if error != data.setdefault("fault", error):
                    raise ValueError(f"{name}: different first error")
            for r in range(1, rounds+1):
                labels = order(i, r) if "test" in programs else ["base"]
                for label in labels:
                    pair = programs["base" if label == "repeat" else label]
                    row, files = sample(work, *pair, case, opts, meta, want, one)
                    if files != data.setdefault("files", files):
                        raise ValueError(f"{name}: changed output artifacts at {label} {r}")
                    data["samples"].append(dict(round=r, label=label, values=row))
                print(name, r, round(row["four_ns"]/1e6, 1), "ms", flush=True)
            (out / f"{name}.json").write_text(json.dumps(data))


def run(args):
    from .report import names, validate
    programs = {"base": (args.compiler, args.probe)}
    if args.candidate:
        programs["test"] = (args.candidate, args.candidate_probe)
    programs = {k: tuple(p.resolve(strict=True) for p in v) for k, v in programs.items()}
    cpus = [int(c) for c in args.cpu.split(",")]
    if len(cpus) != len(set(cpus)) or not set(cpus) <= os.sched_getaffinity(0):
        raise ValueError("need distinct available CPUs")

    def identity():
        return {k: dict(compiler=digest(c), probe=digest(p), version=version(c, "--version"))
                for k, (c, p) in programs.items()}

    result = dict(processor=next(s.split(":", 1)[1].strip() for s in Path("/proc/cpuinfo")
                                .read_text().splitlines() if s.startswith("model name")),
                  kernel=platform.release(), python=platform.python_version(),
                  cpus=cpus, tools=identity(), rounds=args.rounds)
    out = args.out.resolve()
    out.mkdir(parents=True)
    with ProcessPoolExecutor(max_workers=len(cpus)) as pool:
        tasks = [pool.submit(collect, j, cpus, programs, args.rounds, out) for j in range(len(cpus))]
        for task in tasks:
            task.result()
    if identity() != result["tools"]:
        raise ValueError("programs changed")
    result["cases"] = {k: json.loads((out / f"{k}.json").read_bytes()) for k in names()}
    raw = out / "runs.json.gz"
    raw.write_bytes(gzip.compress(json.dumps(result, sort_keys=True).encode(), mtime=0))
    summary = validate(result, strict=False)
    (out / "summary.json").write_text(json.dumps(dict(digest=digest(raw), cases=summary),
                                                indent=2, sort_keys=True)+"\n")
    for k in names():
        (out / f"{k}.json").unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--cpu", default="13")
    parser.add_argument("--rounds", type=int, default=7)
    for name in ("compiler", "probe", "candidate", "candidate-probe"):
        parser.add_argument("--"+name, type=Path)
    args = parser.parse_args()
    if args.check:
        from .report import check
        check(args.check)
    elif not (args.compiler and args.probe and args.out and args.rounds > 0
              and bool(args.candidate) == bool(args.candidate_probe)):
        parser.error("supply --out --compiler --probe and optionally --candidate --candidate-probe")
    else:
        run(args)


if __name__ == "__main__":
    main()
