"""Check sampled properties or inspect internal signals without changing the DUT."""
import argparse
import json
from pathlib import Path
import subprocess

from ..verify.formal import READ, Unknown
from . import AssertPin, Cover, Ordered, Past, Response, Stable, replay
from .formal import check


def property_from(args):
    """Never silently drop an option that changes the meaning of a check."""
    if args.formal and (args.probe or args.cover or args.ordered):
        raise ValueError("--probe, --cover and --ordered require --sim")
    if args.sim and args.depth is not None:
        raise ValueError("--depth is only for --formal")
    if args.response is None and args.enable is not None:
        raise ValueError("--enable requires --response")
    if args.within is not None and not (args.response or args.ordered):
        raise ValueError("--within requires --response or --ordered")
    if args.equals is not None and args.assert_pin is None:
        raise ValueError("--equals requires --assert")
    if args.trigger and not (args.response or args.past or args.assert_pin):
        raise ValueError("--trigger requires --response, --assert or --past")
    if args.cycles is not None and not args.past:
        raise ValueError("--cycles requires --past")
    if args.cancel is not None and not (args.stable or args.past or args.ordered or args.assert_pin):
        raise ValueError("--cancel requires --stable, --assert, --past or --ordered")
    if (args.accept or args.deliver) and not args.ordered:
        raise ValueError("--accept and --deliver require --ordered")
    if args.response is not None:
        if not args.trigger or args.within is None:
            raise ValueError("--response requires --trigger and --within")
        return Response(tuple(args.trigger), args.response, args.within, args.reset, args.enable)
    if args.assert_pin is not None:
        return AssertPin(args.assert_pin, equals=1 if args.equals is None else args.equals,
                         trigger=args.trigger or (), reset=args.reset, cancel=args.cancel)
    if args.cover:
        return Cover(args.cover, args.reset)
    if args.stable:
        if len(args.stable) < 3:
            raise ValueError("--stable needs VALID READY and one or more payload fields")
        valid, ready, *fields = args.stable
        return Stable(valid, ready, fields, args.reset, args.cancel)
    if args.past:
        return Past(*args.past, cycles=1 if args.cycles is None else args.cycles,
                    trigger=args.trigger or (), reset=args.reset, cancel=args.cancel)
    if args.ordered:
        if not args.accept or not args.deliver:
            raise ValueError("--ordered requires --accept and --deliver")
        return Ordered(*args.ordered, args.accept, args.deliver, args.within, args.reset, args.cancel)
    if not args.probe:
        raise ValueError("choose a property or --probe")
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source")
    rules = parser.add_mutually_exclusive_group()
    rules.add_argument("--assert", dest="assert_pin", metavar="PIN",
                       help="require PIN to equal a constant on each selected edge")
    rules.add_argument("--response", help="require a response 1..N edges after each trigger")
    rules.add_argument("--stable", nargs="+", metavar="PIN",
                       help="VALID READY FIELD...: retain a stalled offer on the next edge")
    rules.add_argument("--past", nargs=2, metavar=("SOURCE", "DEST"),
                       help="compare DEST with SOURCE sampled N cycles ago")
    rules.add_argument("--ordered", nargs=2, metavar=("IN_ID", "OUT_ID"),
                       help="each delivered ID consumes one prior acceptance, in order")
    rules.add_argument("--cover", nargs="+", metavar="PIN",
                       help="count edges where all listed bits are high")
    parser.add_argument("--trigger", action="append", help="one-bit pin; repeat for conjunction")
    parser.add_argument("--equals", type=int, help="nonnegative bit pattern for --assert (default 1)")
    parser.add_argument("--within", type=int, help="response deadline (optional for --ordered)")
    parser.add_argument("--cycles", type=int, help="distance for --past (default 1)")
    parser.add_argument("--accept", nargs="+", metavar="PIN", help="all high to enqueue")
    parser.add_argument("--deliver", nargs="+", metavar="PIN", help="all high to dequeue")
    parser.add_argument("--reset", default="rst")
    parser.add_argument("--enable", help="low cancels and inhibits response obligations")
    parser.add_argument("--cancel", help="high cancels history and ignores this sample")
    parser.add_argument("--probe", action="append", metavar="TOP.PATH",
                        help="observe a logical internal signal via Icarus; repeat for more")
    parser.add_argument("--compiler", default="target/release/xumi")
    parser.add_argument("--lib", action="append", default=[])
    parser.add_argument("--library-root", action="append", default=[])
    parser.add_argument("-P", action="append", default=[])
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--sim", type=Path, help="Xumi JSONL inputs, starting with reset")
    modes.add_argument("--formal", choices=READ)
    parser.add_argument("--depth", type=int, help="bounded SAT search depth (default 8)")
    args = parser.parse_args()
    command = [args.compiler, args.source]
    for key, values in [("-P", args.P), ("--lib", args.lib), ("--library-root", args.library_root)]:
        for value in values:
            command.extend((key, value))
    try:
        rule = property_from(args)
        if args.sim:
            rows = [json.loads(line) for line in args.sim.read_text().splitlines()]
            if any(not isinstance(r, dict) or r.keys() != {"inputs"}
                   or not isinstance(r["inputs"], dict) for r in rows):
                raise ValueError("expected JSONL with only an inputs object per line")
            report = replay(command, rule, [r["inputs"] for r in rows],
                            probes=args.probe, reset=args.reset)
        else:
            report = check(command, rule, target=args.formal,
                           depth=args.depth if args.depth is not None else 8)
        code = {"sampled": 0, "proved": 0, "bounded": 0, "covered": 0, "observed": 0,
                "counterexample": 1, "not_triggered": 3, "unobserved": 3, "pending": 3}[report["status"]]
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
