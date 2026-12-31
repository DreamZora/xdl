"""Reject edits, deletions and moves of existing acceptance evidence."""
import argparse
from pathlib import Path
import subprocess
import sys

from . import violations


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("base", help="ancestor commit immediately before the change set")
    args = cli.parse_args()
    try:
        changes = list(violations(Path(__file__).resolve().parents[2], args.base))
    except ValueError as exc:
        cli.error(str(exc))
    except subprocess.CalledProcessError as exc:
        cli.error(f"cannot check Git history from {args.base}; run at repository root "
                  f"with a reachable ancestor ({exc.cmd[2]})")
    if not changes:
        print(f"Evidence preserved since {args.base}, including index and worktree.")
        return 0
    for layer, status, path in changes:
        print(f"{layer} {status} {path!r}", file=sys.stderr)
    print("Keep the original evidence. Save new observations under a new name or directory.",
          file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
