"""Check the BufferedMeter coordinated reset protocol before publishing a trace."""
import argparse
import json
from pathlib import Path

from xumi_tools.coverage import decode
from . import Violation, bind, inspect


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("vectors", type=Path)
    cli.add_argument("--replay", type=Path, help="trusted, receipt-checked replay report")
    args = cli.parse_args()
    try:
        with args.vectors.open("rb") as rows:
            stats = inspect(rows)
        replay = bind(stats, decode(args.replay.read_bytes())) if args.replay else "not_checked"
    except Violation as exc:
        print(json.dumps(dict(status="failed", event=exc.event, code=exc.code, detail=exc.detail)))
        return 1
    except (ValueError, OSError) as exc:
        print(json.dumps(dict(status="invalid", detail=str(exc))))
        return 2
    print(json.dumps(dict(status="passed", replay=replay, protocol=stats)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
