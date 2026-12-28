"""Interleave baseline and candidate V1 requests on the same three directory layouts."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage54perf.__main__ import ROUNDS, host, save, summarize
from ..stage54perf.fixture import require
from ..stage55install.measure import warm
from ..stage56a.__main__ import LAYOUT, prepare


GROUPS = {
    "native_short": ("short", True),
    "native_wide": ("wide", True),
    "native_deep": ("deep", True),
    "exact_deep": ("deep", False),
}


def schedule(number):
    groups = list(GROUPS)
    # Shift the BA pass by two places. Over 12 rounds, every group occurs
    # three times in every position, in both orders at every position.
    offset = (number // 2 + 2 * (number % 2)) % len(groups)
    return groups[offset:] + groups[:offset], "ba" if number % 2 else "ab"


def identity(path):
    return dict(sha256=sha256(path.read_bytes()).hexdigest(), size=path.stat().st_size)


def measure(old, compiler, cpu):
    os.sched_setaffinity(0, {cpu})
    info = host(cpu)
    programs = dict(old=old, new=compiler)
    binaries = {name: identity(path) for name, path in programs.items()}
    rows = []
    reference = None
    with TemporaryDirectory(dir="/tmp") as tmp:
        root = Path(tmp).resolve()
        trees, inputs = prepare(root)
        for number in range(-1, ROUNDS):
            groups, order = schedule(number)
            for group in groups:
                layout, native = GROUPS[group]
                row = dict(group=group, round=number, order=order)
                for side in order:
                    exe = old if side == "a" else compiler
                    elapsed, sv = warm(exe, trees[layout], native)
                    reference = reference or sv
                    require(reference == sv, f"{group} {number} {side}: SV changed")
                    row[side] = dict(warm_sv=elapsed)
                if number >= 0:
                    rows.append(row)
        info["load_end"] = os.getloadavg()
        # The short tree is a parent of the deep one.
        expected = {tree / path: digest for tree in trees.values() for path, digest in inputs.items()}
        actual = {p: sha256(p.read_bytes()).hexdigest() for p in root.rglob("*") if p.is_file()}
        require(actual == expected, "fixture changed")
    for name, exe in programs.items():
        require(identity(exe) == binaries[name], f"{name}: compiler changed")
    return dict(host=info, compilers=binaries, layout=LAYOUT, inputs=inputs,
                sv=reference, rows=rows, summary=summarize(rows))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--old", type=Path, required=True)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--cpu", type=int, default=min(os.sched_getaffinity(0)))
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    report = measure(args.old.resolve(strict=True), args.compiler.resolve(strict=True), args.cpu)
    save(args.out, report)
    for name, result in report["summary"].items():
        print(name, result["warm_sv"])
