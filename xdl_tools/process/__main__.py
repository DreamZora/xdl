"""Replay a trusted local tool record without modifying it."""
import argparse
import json

from . import replay


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("record")
    parser.add_argument("--timeout", type=float)
    args = parser.parse_args()
    attempt = replay(args.record, timeout=args.timeout)
    print(json.dumps(dict(record=str(attempt.directory), **attempt.report), indent=2))
    return int(attempt.status != "ok")


if __name__ == "__main__":
    raise SystemExit(main())
