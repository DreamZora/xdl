"""Compare Xumi structure and generic Yosys cells. No placement or STA."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from . import compare


def main():
    cli = argparse.ArgumentParser(
        description=__doc__, allow_abbrev=False,
        usage="%(prog)s OLD NEW [--compiler PATH] [COMMON] [--old OPTIONS] [--new OPTIONS]",
        epilog="Pass xumi diff input options in pairs, e.g. --lib FILE --old -P W=5 --new -P W=9.")
    cli.add_argument("old")
    cli.add_argument("new")
    cli.add_argument("--compiler", default="target/release/xumi")
    request, options = cli.parse_known_args()
    try:
        with TemporaryDirectory(prefix="xumi-synthesis-") as tmp:
            report = compare(Path(tmp), request.compiler, request.old, request.new, options)
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        cli.error(str(exc))
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
