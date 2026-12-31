"""Run F15 with the isolated candidate built by widths.build."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...stage7d.measure import digest, version
from .build import PATCH, compiler
from .front import compare
from .hardware import memories, quantizers


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--candidate", type=Path, default=compiler(False))
    parser.add_argument("--orc", type=Path, help="the candidate built by widths.build --orc")
    parser.add_argument("--json", type=Path)
    parser.add_argument("--quick", action="store_true")
    args = parser.parse_args()
    original = args.compiler.resolve(strict=True)
    binary = args.candidate.resolve(strict=True)
    orc = args.orc.resolve(strict=True) if args.orc else None
    paths = dict(original=original, candidate=binary, patch=PATCH)
    if orc:
        paths["candidate_orc"] = orc
    if args.json and args.json.resolve() in paths.values():
        parser.error("use a separate report path")
    identities = {k: digest(p) for k, p in paths.items()}
    data = dict(quick=args.quick, sha256=identities)
    if not args.quick:
        data["tools"] = dict(yosys=version("yosys", "-V"), iverilog=version("iverilog", "-V"))
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        data["diagnostics"] = compare(work, original, binary)
        data["memory"] = memories(work, original, binary, orc, args.quick)
        data["quant"] = quantizers(work, original, binary, orc, args.quick)
    if identities != {k: digest(p) for k, p in paths.items()}:
        raise ValueError("compiler or patch changed during the comparison")
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(data, sort_keys=True, indent=2) + "\n")
    print(f"{len(data['diagnostics'])} typing cases, {len(data['memory']['cases'])} RAMs, "
          f"{len(data['quant'])} quantizers. Hardware={not args.quick}, candidate ORC={bool(orc)}")


if __name__ == "__main__":
    main()
