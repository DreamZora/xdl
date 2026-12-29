"""Run the full five-circuit V1 trial in a separate window after 86e."""
import argparse
import os
from pathlib import Path
from time import time_ns

from ..stage72 import encode, require
from ..stage74 import digest
from ..stage87mixed.__main__ import collect
from .identity import tools
from .report import CONTROLS, EDITS, review_gate


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("base", type=Path)
    cli.add_argument("repeat", type=Path)
    cli.add_argument("fast", type=Path)
    cli.add_argument("llvm", type=Path)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--out", type=Path)
    cli.add_argument("--controls", type=Path, default=CONTROLS)
    cli.add_argument("--edits", type=Path, default=EDITS)
    args = cli.parse_args()
    expected = tools()
    programs = {k: getattr(args, k).resolve() for k in expected}
    if args.out:
        args.out.mkdir()
        gate = dict(controls_sha256=digest(args.controls), edit_sha256=digest(args.edits),
                    load1=os.getloadavg()[0], time_ns=time_ns())
        (args.out / "gate.json").write_bytes(encode(gate))
        require(0 <= gate["load1"] < 12, "load precondition failed")
        review_gate(gate, args.controls, args.edits)
    collect(programs, args.out / "samples.json.gz" if args.out else None, expected_tools=expected)


if __name__ == "__main__":
    main()
