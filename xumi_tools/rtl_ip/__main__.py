"""Inspect a trusted Verilog/SV module or integrate it in a Xumi design and replay it."""
import argparse
import json
from pathlib import Path
import subprocess

from . import check, name, parameter


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", nargs="?", help="Xumi top; omit to inspect the RTL alone")
    parser.add_argument("--rtl", required=True, type=Path, action="append", help="trusted local RTL file")
    parser.add_argument("--module", required=True, help="external top module")
    parser.add_argument("--instance", help="unique Xumi leaf path to replace; defaults to the top")
    parser.add_argument("--lib", action="append", default=[])
    parser.add_argument("--library-root", action="append", default=[])
    parser.add_argument("-P", action="append", default=[], metavar="NAME=VALUE")
    parser.add_argument("--compiler", default="target/release/xumi")
    parser.add_argument("--sim", type=Path, help="known Xumi JSONL samples")
    parser.add_argument("--out", type=Path, help="create bound Verilog after both replays pass")
    args = parser.parse_args()
    if not args.source and (args.instance or args.lib or args.library_root or args.sim or args.out):
        parser.error("binding and simulation require a Xumi top")
    if args.out and not args.sim:
        parser.error("--out requires --sim")
    try:
        params = {}
        for item in args.P:
            key, _, value = item.partition("=")
            if key in params or not value.isdecimal():
                raise ValueError(f"E_PARAM: invalid or duplicate {item!r}")
            params[name(key)] = parameter(int(value))
        report = check(args, params)
    except subprocess.TimeoutExpired as exc:
        report = dict(status="timeout", error=str(exc))
    except (ValueError, KeyError, RuntimeError, OSError, TypeError) as exc:
        report = dict(status="error", error=str(exc))
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return {"mismatch": 1, "error": 2, "timeout": 4}.get(report["status"], 0)


if __name__ == "__main__":
    raise SystemExit(main())
