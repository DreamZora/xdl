import argparse
import json
from pathlib import Path

from . import choose, preflight


def main():
    parser = argparse.ArgumentParser(description="Collect three Linux CPU and host-load windows")
    args = parser.add_mutually_exclusive_group(required=True)
    args.add_argument("--check", type=Path)
    args.add_argument("--out", type=Path)
    options = parser.parse_args()
    if options.check:
        report = json.loads(options.check.read_bytes())
        if choose(report["environment"]) != report["decision"]:
            raise ValueError("environment decision changed")
    else:
        environment = preflight()
        report = dict(environment=environment, decision=choose(environment))
        with options.out.open("x") as f:
            print(json.dumps(report, indent=2, sort_keys=True), file=f)
    print(report["decision"])


if __name__ == "__main__":
    main()
