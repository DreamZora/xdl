"""Reproduce and isolate the Fir5 synthesis delta before testing a replacement."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage7a.runner import invoke, success
from ..stage7d.measure import digest, version
from .circuits import CASES, DOUBLE, ENTRY, LIB, MUL, WIRED, source
from .fir import compare
from .units import compare_units


def inputs():
    sources = {tag: source(tag) for tag in CASES}
    sources.update(entry=ENTRY, original_multiplier=MUL, parameterized=DOUBLE, candidate=WIRED)
    for path in ("std/XRoundEven.xdl", "trial/XExtend.xdl", "trial/XNarrow.xdl", "std/numeric.xdl"):
        sources[path] = (LIB / path).read_text()
    return {k: sha256(text.encode()).hexdigest() for k, text in sources.items()}


def one_fraction_bit(compiler):
    with TemporaryDirectory(prefix="round-") as tmp:
        work = Path(tmp)
        rows = []
        for x in range(-8, 8):
            expected = dict(rounded=round(Fraction(x, 2)) % 16, inexact=x % 2)
            rows.append(json.dumps(dict(inputs=dict(data_in=x % 16), expect=expected)))
        (work / "rows.jsonl").write_text("\n".join(rows) + "\n")
        result = success(invoke(work, [compiler, LIB / "std/XRoundEven.xdl", "-P", "W=4",
                                       "-P", "F=1", "--sim", "rows.jsonl"]))
        done = json.loads(result.splitlines()[-1])
        if done != dict(status="ok", checked=16, samples=16, engine="interpreter"):
            raise ValueError("incomplete single-bit rounding test")
        return done


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", required=True, type=Path)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--json", required=True, type=Path)
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    if args.jobs < 1 or args.json.resolve() == compiler:
        parser.error("positive --jobs and a separate output file required")
    result = dict(compiler=digest(compiler), yosys=version("yosys", "-V"),
                  iverilog=version("iverilog", "-V"), sources=inputs(),
                  f1=one_fraction_bit(compiler))
    with ThreadPoolExecutor(args.jobs) as workers:
        result["fir"] = compare(compiler, workers)
        result["units"] = compare_units(compiler, workers)
    if result["compiler"] != digest(compiler) or result["sources"] != inputs():
        raise ValueError("inputs changed during measurement")
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    main()
