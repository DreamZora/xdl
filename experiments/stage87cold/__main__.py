"""Use the registered program identities and the complete 87c protocol."""
import argparse
import os
from pathlib import Path
from time import time_ns

from ..stage72 import encode, require
from ..stage87mixed.__main__ import collect
from .report import SECOND, tools


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("build", "base", "llvm"):
        cli.add_argument(name, type=Path)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--out", type=Path)
    args = cli.parse_args()
    programs = dict(base=args.base.resolve(), repeat=(args.build / "original").resolve(),
                    fast=(args.build / "fast").resolve(), llvm=args.llvm.resolve())
    expected = tools(SECOND)
    if args.out:
        args.out.mkdir()
        gate = dict(load1=os.getloadavg()[0], time_ns=time_ns())
        (args.out / "gate.json").write_bytes(encode(gate))
        require(0 <= gate["load1"] < 12, "load precondition failed")
    collect(programs, args.out / "samples.json.gz" if args.out else None, expected_tools=expected)


if __name__ == "__main__":
    main()
