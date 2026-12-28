"""Hold source bytes constant and vary either length or depth of the V1 workspace."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage54perf.__main__ import ROUNDS, host, save, summarize
from ..stage54perf.fixture import require, sources
from ..stage55install.audit import inspect
from ..stage55install.measure import warm

DEEP = "/".join(["subdir"] * 8)
LAYOUT = {"short": "subdir", "wide": "d" * len(DEEP), "deep": DEEP}
PAIRS = {"length": ("short", "wide"), "depth": ("wide", "deep")}
MODES = ("exact", "native")


def prepare(root):
    trees, hashes = {}, {}
    for name, suffix in LAYOUT.items():
        path = root / suffix
        path.mkdir(parents=True)
        sources(path, True)
        inputs = {str(p.relative_to(path)): sha256(p.read_bytes()).hexdigest()
                  for p in sorted(path.rglob("*")) if p.is_file()}
        if hashes:
            require(hashes == inputs, "mismatched input fixtures")
        trees[name] = path
        hashes = inputs
    return trees, hashes


def schedule(number):
    groups = [(mode, axis) for mode in MODES for axis in PAIRS]
    # Within each full block of eight rounds each pair starts in each slot
    # both ways. Rotate only after swapping the sides.
    offset = (number // 2) % len(groups)
    for mode, axis in groups[offset:] + groups[:offset]:
        yield mode, axis, "ba" if number % 2 else "ab"


def measure(exe, cpu):
    os.sched_setaffinity(0, {cpu})
    info = host(cpu)
    binary = sha256(exe.read_bytes()).hexdigest()
    rows, counters = [], {}
    reference = None
    with TemporaryDirectory(dir="/tmp") as tmp:
        trees, inputs = prepare(Path(tmp).resolve())
        for i in range(-1, ROUNDS):
            for mode, axis, order in schedule(i):
                row = dict(group=f"{mode}_{axis}", round=i, order=order)
                for side in order:
                    path = trees[PAIRS[axis][side == "b"]]
                    elapsed, sv = warm(exe, path, mode == "native")
                    reference = reference or sv
                    require(reference == sv, "SV changed across working directories")
                    row[side] = dict(warm_sv=elapsed)
                if i >= 0:
                    rows.append(row)
        info["load_end"] = os.getloadavg()
        # Do not attach strace to any of the timed processes.
        for name, work in trees.items():
            counters[name] = {}
            for mode in MODES:
                counts, sv = inspect(exe, work, mode == "native")
                require(reference == sv, "traced SV changed")
                counters[name][mode] = counts
    require(binary == sha256(exe.read_bytes()).hexdigest(), "binary changed")
    return dict(host=info, compiler=binary, sv=reference, layout=LAYOUT, inputs=inputs,
                counts=counters, rows=rows, summary=summarize(rows))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--cpu", type=int, default=min(os.sched_getaffinity(0)))
    cli.add_argument("--out", required=True, type=Path)
    args = cli.parse_args()
    report = measure(args.compiler.resolve(strict=True), args.cpu)
    save(args.out, report)
    for name, result in report["summary"].items():
        print(name, result["warm_sv"])
