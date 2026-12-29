"""Check a next-cycle or bounded response on a trace or with Yosys SAT."""
import argparse
import json
from pathlib import Path
import subprocess

from ..verify.formal import READ, Unknown
from . import Response, replay
from .formal import check


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source")
    parser.add_argument("--trigger", action="append", required=True,
                        help="one-bit pin; repeat for conjunction")
    parser.add_argument("--response", required=True)
    parser.add_argument("--within", type=int, required=True)
    parser.add_argument("--reset", default="rst")
    parser.add_argument("--enable", help="low cancels and inhibits obligations")
    parser.add_argument("--compiler", default="target/release/xdl")
    parser.add_argument("--lib", action="append", default=[])
    parser.add_argument("--library-root", action="append", default=[])
    parser.add_argument("-P", action="append", default=[])
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--sim", type=Path, help="XDL JSONL inputs, starting with reset")
    modes.add_argument("--formal", choices=READ)
    parser.add_argument("--depth", type=int, help="bounded SAT search depth (default 8)")
    args = parser.parse_args()
    if args.sim and args.depth is not None:
        parser.error("--depth is only for --formal")
    command = [args.compiler, args.source]
    for key, values in [("-P", args.P), ("--lib", args.lib), ("--library-root", args.library_root)]:
        for value in values:
            command.extend((key, value))
    try:
        rule = Response(tuple(args.trigger), args.response, args.within, args.reset, args.enable)
        if args.sim:
            rows = [json.loads(line) for line in args.sim.read_text().splitlines()]
            if any(not isinstance(r, dict) or r.keys() != {"inputs"}
                   or not isinstance(r["inputs"], dict) for r in rows):
                raise ValueError("expected JSONL with only an inputs object per line")
            report = replay(command, rule, [r["inputs"] for r in rows])
        else:
            report = check(command, rule, target=args.formal,
                           depth=args.depth if args.depth is not None else 8)
        code = {"sampled": 0, "proved": 0, "bounded": 0, "counterexample": 1,
                "not_triggered": 3, "unobserved": 3, "pending": 3}[report["status"]]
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
