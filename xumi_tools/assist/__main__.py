"""Query Xumi objects or compare the full observed effects of unsaved changes."""
import argparse
import json
from pathlib import Path
import subprocess

from . import assess, Diagnostic, unique


def assignment(text):
    key, sep, value = text.partition("=")
    if not sep or not key or not value:
        raise argparse.ArgumentTypeError("expected KEY=VALUE")
    return key, value


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("top", type=Path, help="Xumi top file or xumi.toml workspace")
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--lib", dest="libs", type=Path, action="append", default=[])
    cli.add_argument("--library", type=assignment, action="append", default=[], metavar="KEY=PATH")
    cli.add_argument("-P", dest="params", type=assignment, action="append", default=[], metavar="NAME=NUM")
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--sim", type=Path, help="checked --sim JSONL for complete replay")
    mode.add_argument("--events", type=Path, help="explicit clock levels and after-event observations")
    cli.add_argument("--baseline", type=Path, help="require unchanged inputs from this prior JSON report")
    cli.add_argument("--replace", type=assignment, action="append", default=[], metavar="SOURCE=DRAFT",
                     help="also replay with this in-memory replacement, repeatable")
    cli.add_argument("--capture", type=Path, help="verify and save a new original mismatch bundle, embeds sources")
    cli.add_argument("--path", help="signal name or fully qualified Top.instance.signal")
    cli.add_argument("--sample", "--event", type=int, default=1, help="1-based sample/event for --path")
    cli.add_argument("--phase", choices=("before", "after"), default="after")
    cli.add_argument("--bit", type=int)
    cli.add_argument("--witnesses", type=int, default=12, help="maximum groups to trace, 1..32")
    cli.add_argument("--limit", type=int, default=192, help="maximum rows for each static query")
    cli.add_argument("--history", type=int, default=1, help="maximum adjacent samples for each query")
    args = vars(cli.parse_args())
    try:
        args["libraries"] = unique(args.pop("library"))
        args["replace"] = unique(args["replace"])
        args["params"] = unique((key, int(v)) for key, v in args["params"])
        result = assess(**args)
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        detail = error.detail if isinstance(error, Diagnostic) else dict(
            code=getattr(error, "code", "E_ASSIST"), message=str(error))
        print(json.dumps(dict(format="xumi-assist-v1", diagnostic=detail), ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False))
    checked = result.get("candidate", result.get("simulation"))
    return int(bool(checked and checked["differences"]))


if __name__ == "__main__":
    raise SystemExit(main())
