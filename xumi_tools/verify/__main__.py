"""Check a Xumi output against trusted local Reference and Monitor modules with Yosys SAT."""

import argparse
import json
from pathlib import Path
import shutil
import subprocess

from .formal import READ, Unknown, verify


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source")
    parser.add_argument("--spec", required=True, help="local Verilog specification")
    parser.add_argument("--compiler", default="target/release/xumi")
    parser.add_argument("--yosys", default="yosys")
    parser.add_argument("--target", choices=READ, default="sv")
    parser.add_argument("--depth", type=int, default=8, help="last sequential step (min 2)")
    parser.add_argument("-P", metavar="NAME=VALUE", action="append", default=[])
    parser.add_argument("--lib", action="append", default=[])
    parser.add_argument("--library", metavar="KEY=PATH", action="append", default=[])
    args = parser.parse_args()
    command = [args.compiler, args.source]
    for key, values in [("-P", args.P), ("--lib", args.lib), ("--library", args.library)]:
        for value in values:
            command.extend((key, value))
    try:
        yosys = shutil.which(args.yosys)
        if not yosys:
            raise FileNotFoundError(args.yosys)
        report = verify(command, args.spec, target=args.target, depth=args.depth,
                        yosys=str(Path(yosys).resolve()))
        code = {"proved": 0, "bounded": 0, "counterexample": 1, "uncovered": 3}[report["status"]]
    except (TimeoutError, subprocess.TimeoutExpired) as error:
        code, report = 4, dict(status="timeout", error=str(error))
    except Unknown as error:
        code, report = 5, dict(status="unknown", error=str(error))
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as error:
        code, report = 2, dict(status="error", error=str(error))
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
