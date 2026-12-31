"""Explain the common diagnostic without modifying or regrading either answer."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.stage91.types.check import equal
from .check import ARMS, HERE, SOURCE, simulate
from .oracle import WIDTHS, vectors


def reorder(source):
    raw = "    drive raw = full\n"
    equal(source.count(raw), 1, "raw driver")
    return source.replace(raw, "").replace("    drive command", raw + "    drive command")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", required=True, type=Path)
    parser.add_argument("--baseline", required=True, type=Path)
    args = parser.parse_args()
    baseline = args.baseline.resolve(strict=True)
    compiler = args.compiler.resolve(strict=True)
    cases = {}
    for arm in ARMS:
        first = (HERE / "answers" / arm / "first" / SOURCE).read_text()
        cases[arm + " reordered"] = (compiler, reorder(first))
    cases["uint repair"] = (baseline, (HERE / "answers/uint/repair" / SOURCE).read_text())

    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / SOURCE).write_text((HERE / "sint.xum").read_text())
        error = simulate(work, [baseline, SOURCE], list(vectors(3, 2, original=True)))
        equal(error.startswith(f"{SOURCE}:2:17: E_SYNTAX:") and "got sint" in error, True, error)
        print("baseline:", error)
        for label, (exe, source) in cases.items():
            (work / SOURCE).write_text(source)
            total = 0
            for a, b in WIDTHS:
                rows = list(vectors(a, b))
                cli = [exe, SOURCE, "-P", f"A={a}", "-P", f"B={b}"]
                equal(simulate(work, cli, rows), None, (label, a, b))
                total += len(rows)
            print(f"{label}: {total} samples checked")


if __name__ == "__main__":
    main()
