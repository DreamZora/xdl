"""Replay one existing Dispatch timing directory, preserving the mapping inputs."""
import argparse
import json
from pathlib import Path

from . import replay


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path, help="directory containing mapped.v and map.lib")
    parser.add_argument("--lag", type=int, choices=(2, 3), required=True)
    args = parser.parse_args()
    print(json.dumps(replay(args.work, args.lag), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
