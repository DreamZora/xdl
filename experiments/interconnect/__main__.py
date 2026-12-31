"""Run R4b interconnect checks. Full mode needs Icarus and Yosys."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..syntax.verify_rtl import run
from .faults import FAULTS, mutations
from .replay import CASES, check


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", required=True, type=Path)
    parser.add_argument("--orc", type=Path, help="require explicit ORC in addition to interpreter")
    parser.add_argument("--quick", action="store_true",
                        help="only check Xumi through first response, no RTL or mutations")
    parser.add_argument("--only", choices=CASES, help="run one configuration")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    binaries = {"interpreter": args.compiler.resolve(strict=True)}
    if args.orc:
        binaries["orc"] = args.orc.resolve(strict=True)

    def builds():
        return {key: sha256(p.read_bytes()).hexdigest() for key, p in binaries.items()}

    tools = [run(Path.cwd(), binaries["interpreter"], "--version").splitlines()[0]]
    if not args.quick:
        tools.extend(run(Path.cwd(), tool, "-V").splitlines()[0] for tool in ("iverilog", "yosys"))
    report = dict(binaries=builds(), tools=tools, quick=args.quick, projects={})
    for name in ([args.only] if args.only else CASES):
        with TemporaryDirectory() as tmp:
            result = check(Path(tmp), name, binaries, args.quick)
        if name in FAULTS and not args.quick:
            with TemporaryDirectory() as tmp:
                result["faults"] = mutations(Path(tmp), name, binaries)
        report["projects"][name] = result
        paths = list(binaries) + ([] if args.quick else ["SV", "V", "SV netlist", "V netlist"])
        print(f"{name}: {result['samples']} samples on {', '.join(paths)}, "
              f"{len(result.get('faults', {}))} mutations", flush=True)
    if report["binaries"] != builds():
        raise ValueError("compiler changed during replay")
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
