"""Diagnostic only: compiler footprint and first response with the same hardware sources."""
import argparse
from collections import defaultdict
import gzip
import json
from pathlib import Path
import shutil
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ..stage72 import require
from ..stage74 import digest, encoded
from ..stage83legacy import read
from ..stage87counter.__main__ import child, exchange
from ..stage87mixed import fixture
from ..stage87mixed.checks import sequence
from ..stage87startup.__main__ import ready
from ..stage88release.build import binary
from . import HERE, RECEIPT
from .build import FINAL, compile_tree, identity

PROFILES = {"thin": {"lto": "thin"}, "one": {"codegen-units": 1},
            "size": {"opt-level": "s", "lto": "thin"},
            "opt": {"lto": "thin", "opt-level": 2, "codegen-units": 1},
            "fat": {"lto": "fat", "codegen-units": 1}}
CASES = ("pipe", "alu", "mixed")


def build_options(build, options):
    identity(build)
    require((HERE.parents[1] / "target").resolve() in options.parents, "use a fresh directory under target/")
    require(build not in options.parents, "keep options outside the reference build")
    options.mkdir(parents=True)
    for key, profile in PROFILES.items():
        tree = options / key
        shutil.copytree(build / "B", tree, ignore=shutil.ignore_patterns("target"))
        with (tree / "Cargo.toml").open("a") as manifest:
            manifest.write("\n[profile.release]\n")
            for name, value in profile.items():
                manifest.write(f"{name} = {json.dumps(value)}\n")
        compile_tree(tree)


def sample(directory, exe, steps):
    def faults():
        return int(Path(f"/proc/{proc.pid}/stat").read_text().split()[9])

    times = {}
    start = perf_counter_ns()
    with child(directory, exe, int(len(steps) > 2)) as proc:
        ready(proc)
        times["ready"] = perf_counter_ns() - start
        initial = faults()
        for key, req, expected in steps:
            raw, metrics = exchange(proc, req, False)
            require(raw == expected, "changed response")
            times[key] = metrics["cpu"]
            if key == "source":
                times["minor_faults"] = faults() - initial
    return times


def collect(build, options):
    import tomllib
    from ..stage88stream.__main__ import source
    programs = {k: binary(build, k) for k in "AB"}
    require({k: digest(p) for k, p in programs.items()} == read(RECEIPT)["programs"], "base programs")
    base = build / "B"
    for key, profile in PROFILES.items():
        root = options / key
        config = tomllib.loads((root / "Cargo.toml").read_text())
        require(config.pop("profile")["release"] == profile and
                config == tomllib.loads((base / "Cargo.toml").read_text()), "configuration")
        for f in (base / "src").rglob("*.rs"):
            require(digest(f) == digest(root / f.relative_to(base)), "compiler source")
        programs[key] = binary(options, key)
    stats = {k: dict(size=p.stat().st_size, sha=digest(p), source=source(p.parents[3]))
             for k, p in programs.items()}
    rows = []
    with TemporaryDirectory() as tmp:
        tasks = {}
        for key in CASES:
            folder = Path(tmp) / key
            folder.mkdir()
            tasks[key] = folder, list(sequence(fixture(key, folder), root=folder))
        keys = list(programs)
        for i in range(42):
            for name in CASES:
                folder, steps = tasks[name]
                for key in keys[i % len(keys):] + keys[:i % len(keys)]:
                    times = sample(folder, programs[key], steps if i % 6 == 0 else steps[:2])
                    rows.append([i, name, key, times])
    return dict(programs=stats, rows=rows)


def validate(data):
    before, after = read(RECEIPT), read(FINAL)
    keys = ["A", "B", *PROFILES]
    require(set(data["programs"]) == set(keys), "profile names")
    for key, info, label in (("A", before, "A"), ("B", before, "B"), ("opt", after, "B")):
        program = data["programs"][key]
        require(program["sha"] == info["programs"][label] and program["source"] == info["sources"][label],
                "profile identity")
    expected = [(i, name, key) for i in range(42) for name in CASES
                for key in keys[i % len(keys):] + keys[:i % len(keys)]]
    for (i, name, key, times), triplet in zip(data["rows"], expected, strict=True):
        require((i, name, key) == triplet, "profile order")
        fields = {"ready", "minor_faults", "source", "cold"}
        if i % 6 == 0:
            fields.update(("long", "again", "reuse", "error", "repair"))
        require(times.keys() == fields and all(type(v) is int and v >= 0 for v in times.values()),
                "profile sample")


def review(data):
    validate(data)
    cases = defaultdict(list)
    for _, name, key, times in data["rows"]:
        cases[name, key].append(times)
    for key in ("A", "B", *PROFILES):
        for name in CASES:
            rows = cases[name, key]
            print(key, name, *(round(median(r[k] for r in rows if k in r) / scale, 1)
                               for k, scale in (("ready", 1000), ("minor_faults", 1), ("source", 1000),
                                                ("cold", 1000), ("long", 1000))))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--work", type=Path)
    cli.add_argument("--options", type=Path)
    cli.add_argument("--out", type=Path)
    cli.add_argument("--build", action="store_true")
    args = cli.parse_args()
    if args.build and args.work and args.options and not args.out:
        build_options(args.work.resolve(), args.options.resolve())
    elif not args.build and args.work and args.options and args.out:
        result = collect(args.work.resolve(), args.options.resolve())
        with args.out.open("xb") as stream:
            stream.write(gzip.compress(encoded(result), mtime=0))
        review(result)
    elif not any(vars(args).values()):
        review(read(HERE / "profiles.json.gz"))
    else:
        cli.error("provide --work, --options and either --build or --out")
