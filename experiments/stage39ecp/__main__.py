"""Rebuild the 39b ECP5 matrix from three independently selected compilers."""
import argparse
import json
from pathlib import Path

from ..stage39b.shared import require
from . import CASES, HERE
from .audit import fault, inspect_case
from .flow import generate


def report(base, model):
    tools = json.loads((base/"tools.json").read_bytes())
    rows = [inspect_case(base, depth, variant) for depth, variant in CASES]
    return dict(tools=tools, fault=fault(base, model), cases=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--rtl", type=Path, required=True)
    parser.add_argument("--word", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    base = args.out.resolve()
    compilers = dict(default=args.compiler.resolve(strict=True),
                     forward_sv=args.rtl.resolve(strict=True), forward_il=args.word.resolve(strict=True))
    model = generate(base, compilers, args.jobs)
    result = report(base, model)
    (base/"result.json").write_text(json.dumps(result, sort_keys=True, indent=2)+"\n")
    if args.compare:
        require(result == json.loads((HERE/"result.json").read_bytes()), "archive differs")
    print("verified", len(result["cases"]), "cases and damaged INITVAL")


if __name__ == "__main__":
    main()
