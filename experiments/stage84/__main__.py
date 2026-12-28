"""Independently rebuild the frozen source or inspect already built local files."""
from argparse import ArgumentParser
import os
from pathlib import Path
import subprocess
import sys

from . import HERE, REV, ROOT, digest, encode, inspect, read, require


def rebuild(work):
    tree = work/"tree"
    work.mkdir(parents=True)
    subprocess.run(["git", "clone", "-q", "--no-local", "--no-checkout", ROOT.parent, tree], check=True)
    subprocess.run(["git", "checkout", "-q", "--detach", REV], cwd=tree, check=True)
    env = dict(os.environ, CARGO_NET_OFFLINE="true")
    for name in ("XDL", "XDL_COMPILER", "XDL_EDITOR_COMPILER", "CARGO_TARGET_DIR", "PYTHONPATH"):
        env.pop(name, None)
    before = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tree, text=True)
    require(before.strip() == REV, "wrong source")
    subprocess.run([sys.executable, "-m", "experiments.stage72", "--out", work/"dist"],
                   cwd=tree, env=env, check=True, stdout=sys.stderr)
    require(not subprocess.check_output(["git", "status", "--porcelain"], cwd=tree), "dirty tree")
    return inspect(work/"dist")


def main():
    cli = ArgumentParser(description=__doc__)
    arg = cli.add_mutually_exclusive_group(required=True)
    arg.add_argument("--rebuild", type=Path, help="new directory for local clone and package")
    arg.add_argument("--dist", type=Path, help="existing candidate dist with kit and receipts")
    cli.add_argument("--check", action="store_true", help="compare to recorded independent build")
    args = cli.parse_args()
    record = rebuild(args.rebuild.resolve()) if args.rebuild else inspect(args.dist.resolve())
    if args.check:
        require(record == read(HERE/"rebuild.json"), "different candidate")
        print("Verified local candidate", digest(encode(record)))
    else:
        sys.stdout.buffer.write(encode(record))


if __name__ == "__main__":
    main()
