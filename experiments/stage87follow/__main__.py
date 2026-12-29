"""Exercise controls, then the unchanged seven V1 requests with the new 86f binary."""
import argparse
import gzip
import os
from pathlib import Path
from time import time_ns

from ..stage72 import encode
from ..stage74 import digest, encoded
from ..stage83legacy import read
from ..stage87mixed.__main__ import collect
from ..stage87paired.controls import collect as boundaries
from . import CONTROLS, EDITS
from .report import admit, controls, tools


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    names = ("base", "repeat", "fast", "llvm")
    for field in names:
        cli.add_argument(field, type=Path)
    cli.add_argument("--controls", type=Path, default=CONTROLS)
    cli.add_argument("--edits", type=Path, default=EDITS)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--out", type=Path)
    args = cli.parse_args()
    expected = tools()
    programs = {k: getattr(args, k).resolve() for k in names}
    if args.check:
        with args.controls.open("xb") as stream:
            data = boundaries(programs, expected_tools=expected)
            stream.write(gzip.compress(encoded(data), mtime=0))
        print(encode(controls(read(args.controls))).decode(), end="")
    else:
        args.out.mkdir()
        gate = dict(controls=digest(args.controls), edit_window=digest(args.edits),
                    load1=os.getloadavg()[0], time_ns=time_ns())
        (args.out / "gate.json").write_bytes(encode(gate))
        admit(gate, args.controls, args.edits)
    collect(programs, args.out / "samples.json.gz" if args.out else None, expected_tools=expected)


if __name__ == "__main__":
    main()
