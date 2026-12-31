"""Verify N3.1 with a separate synchronous array and the original N2 sources."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...syntax.verify_rtl import ROOT, run
from ..__main__ import digest
from ..replay import TARGETS
from .hardware import hardware
from .oracle import events
from .runner import program, replay


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--orc", type=Path, help="also check the 512-bit engine boundary")
    parser.add_argument("--quick", action="store_true", help="run both Xumi versions without synthesis")
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    binary = args.compiler.resolve(strict=True)
    jit = args.orc.resolve(strict=True) if args.orc else None
    if args.jobs < 1 or (args.json and args.json.resolve() in (binary, jit)):
        parser.error("positive job count and separate report path required")
    with TemporaryDirectory() as tmp:
        report = replay(binary, Path(tmp), jit)
    print("N2 and N3.1 interpreters passed", report["coverage"], flush=True)
    report["tools"] = dict(compiler=run(ROOT, binary, "--version").strip())
    if not args.quick:
        report["tools"].update(yosys=run(ROOT, "yosys", "-V").splitlines()[0],
                               iverilog=run(ROOT, "iverilog", "-V").splitlines()[0])
        rows = list(events())

        def one(target):
            with TemporaryDirectory() as tmp:
                work = Path(tmp)
                return hardware(work, program(work, binary), rows, target)

        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            actual = dict(zip(TARGETS, pool.map(one, TARGETS), strict=True))
        traces = {v[k]["trace_sha256"] for v in actual.values() for k in ("raw", "mapped")}
        if len(traces) != 1:
            raise ValueError("unexpected trace differences across hardware formats")
        report["hardware"] = actual
        print("All four formats passed before and after synthesis")
    if (digest(binary) != report["compiler"]
            or jit and digest(jit) != report["implicit"]["orc_rejection"]["compiler"]):
        raise ValueError("compiler changed during replay")
    if args.json:
        args.json.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    main()
