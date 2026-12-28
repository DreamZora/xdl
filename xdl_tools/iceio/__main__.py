"""Compare a trusted iCE40 simulation with an independent UTF-8 stdout trace."""
import argparse
import json
from pathlib import Path
from subprocess import TimeoutExpired
import sys

from . import MODES, replay


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=MODES, required=True,
                        help="applies to the entire netlist, model and testbench")
    parser.add_argument("--model", type=Path, required=True, help="original Yosys 0.52 ice40/cells_sim.v")
    parser.add_argument("--netlist", type=Path, required=True)
    parser.add_argument("--bench", type=Path, required=True)
    parser.add_argument("--top", default="tb")
    parser.add_argument("--input", type=Path, action="append", dest="inputs", default=[],
                        help="copy a data file by basename (repeatable)")
    parser.add_argument("--expected", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True, help="fresh simulation directory")
    args = parser.parse_args()
    try:
        report = replay(**vars(args))
    except (OSError, ValueError, TimeoutExpired) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps(report, sort_keys=True))
    return int(report["status"] != "match")


if __name__ == "__main__":
    sys.exit(main())
