"""Check finite registered streams on Xumi traces. This does not invoke a solver."""

import argparse
from pathlib import Path
import subprocess

from .monitor import Contract
from .replay import decode, encode, execute


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source")
    parser.add_argument("--compiler", default="target/release/xumi")
    parser.add_argument("--lib", action="append", default=[])
    parser.add_argument("--library", metavar="KEY=FILE", action="append", default=[])
    parser.add_argument("-P", action="append", default=[], metavar="NAME=VALUE")
    timeline = parser.add_mutually_exclusive_group()
    timeline.add_argument("--sim", type=Path, help="implicit edge JSONL stimulus")
    timeline.add_argument("--events", type=Path, help="explicit clock JSONL stimulus")
    parser.add_argument("--valid", help="registered valid output, default valid_out")
    parser.add_argument("--ready", help="consumer ready input, default ready_out")
    parser.add_argument("--field", action="append", help="held output, repeat per field")
    parser.add_argument("--clear", help="active-high synchronous cancellation input for reset none")
    parser.add_argument("--order", nargs=4, metavar=("VALID_IN", "READY_IN", "TAG_IN", "TAG_OUT"),
                        help="track accepted identifiers in order with no combinational bypass")
    witness = parser.add_mutually_exclusive_group()
    witness.add_argument("--capture", type=Path, help="write a new file through the first difference")
    witness.add_argument("--replay", type=Path, help="check a prefix on exactly the same revision")
    args = parser.parse_args()
    command = [args.compiler, args.source]
    for flag, values in (("--lib", args.lib), ("--library", args.library)):
        for value in values:
            command += [flag, value]
    params = [arg for value in args.P for arg in ("-P", value)]
    try:
        spec = None
        if any((args.field, args.order, args.clear, args.valid, args.ready)):
            spec = Contract(args.valid or "valid_out", args.ready or "ready_out", args.field,
                            args.clear, args.order)
        mode = "sim" if args.sim else "events" if args.events else None
        path = args.sim or args.events
        rows = [decode(line) for line in path.read_text().splitlines()] if path else None
        report = execute(command, params, mode=mode, requests=rows, spec=spec,
                         capture=args.capture, replay=args.replay)
        code = dict(sampled=0, failed=1, uncovered=3, incomplete=3, unknown=5)[report["status"]]
    except subprocess.TimeoutExpired as error:
        code, report = 4, dict(status="timeout", error=str(error))
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as error:
        code, report = 2, dict(status="error", error=str(error))
    print(encode(report))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
