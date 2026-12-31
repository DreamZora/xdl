"""Check compiled storage on the 8b.1 corpus with the Rust simulation CLI."""

import argparse
import json
from pathlib import Path

from ...stage7d.measure import digest, version
from .runner import run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--orc", type=Path, help="also test rejection by an LLVM-enabled binary")
    parser.add_argument("--quick", action="store_true", help="restrict the regular matrix to W=8 D=3")
    parser.add_argument("--json", type=Path, help="write the complete report to a file")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    orc = args.orc.resolve(strict=True) if args.orc else None
    binaries = dict(compiler=compiler, orc=orc)
    ids = {k: digest(p) for k, p in binaries.items() if p}
    report = dict(quick=args.quick, binaries=ids, version=version(compiler, "--version"))
    report.update(run(compiler, orc, args.quick))
    if ids != {k: digest(p) for k, p in binaries.items() if p}:
        raise ValueError("a compiler binary changed during replay")
    if args.json:
        args.json.write_text(json.dumps(report, indent=2) + "\n")
    rows = report["configs"].values()
    samples = sum(c["samples"] for c in rows)
    fifo = sum(c["samples"] for c in rows if c["sim_rejected_at"] is None)
    print(f"{len(rows)} configurations, {samples} samples, {2*samples} events per output format")
    print(f"{fifo} FIFO samples on --sim, {sum(c['falling'] for c in rows)} falling-edge cases")
    print(f"{len(report['faults'])} first differences, {report['propagation_samples']} propagation samples")
    print("ORC memory rejection checked" if orc else "ORC not tested")


if __name__ == "__main__":
    main()
