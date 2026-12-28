"""Inspect and lock local extensions, or explicitly invoke a trusted package tool."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

from . import require, resolve


def command(argv):
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--extension", type=Path, action="append", required=True, metavar="DIR")
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--write-lock", type=Path, help="create a new lock file")
    mode.add_argument("--locked", type=Path, help="compare declarations and all registered inputs")
    cli.add_argument("--run", metavar="PACKAGE:TASK", help="run trusted code, put arguments after --")
    stop = argv.index("--") if "--" in argv else len(argv)
    args = cli.parse_args(argv[:stop])
    rest = argv[stop + 1:]
    selection = resolve(args.extension, base=Path.cwd())
    record = selection.lock()
    content = json.dumps(record, sort_keys=True, indent=2) + "\n"
    if args.locked:
        # The native compiler writes UTF-8 paths. Keep exact comparisons so
        # duplicate keys cannot be hidden by deserializing the supplied lock.
        saved = args.locked.read_text(encoding="utf-8")
        require(saved == content or saved == json.dumps(
            record, sort_keys=True, indent=2, ensure_ascii=False) + "\n",
            f"changed extension lock {args.locked}")
    if args.run is None:
        require(not rest, "adapter arguments require --run")
        if args.write_lock:
            with args.write_lock.open("x") as file:
                file.write(content)
        sys.stdout.write(content)
        return 0
    require(args.write_lock is None, "create the lock before running the tool")
    owner, _, task = args.run.partition(":")
    pkg = selection.packages.get(owner)
    require(pkg and task in pkg.tools, f"unknown public tool {args.run}")
    # This is an explicitly requested external program, not a sandbox.
    env = os.environ.copy()
    prefix = str(Path(__file__).resolve().parents[2])
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [prefix, env.get("PYTHONPATH")]))
    result = subprocess.run([sys.executable, pkg.tools[task], *rest], env=env)
    require(resolve(args.extension, base=Path.cwd()).lock() == record,
            f"package changed while running {args.run}")
    return result.returncode


def main():
    try:
        return command(sys.argv[1:])
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"E_EXTENSION: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
