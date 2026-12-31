"""Resolve local Xumi packages and build them with a caller-selected Xumi compiler."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

from . import ProjectError, build, resolve
from .build import EMITS


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--inputs", action="store_true", help="inspect inputs, add --compiler to discover imports")
    parser.add_argument("--compiler", type=Path, help="trusted Rust Xumi executable")
    parser.add_argument("--extension", type=Path, action="append", default=[], metavar="DIR",
                        help="add an extension package directory relative to the caller (repeatable)")
    lock = parser.add_mutually_exclusive_group()
    lock.add_argument("--locked", action="store_true", help="require a matching lock even for a flat project")
    lock.add_argument("--write-lock", action="store_true", help="replace the lock after a successful build")
    parser.add_argument("--cache", type=Path, help="trusted directory for reusable independent artifacts")
    parser.add_argument("--unit", help="build only this package and its dependencies")
    parser.add_argument("--events", action="store_true", help="replay all tests with explicit clock levels")
    parser.add_argument("--emit", choices=EMITS, help="print a selected artifact instead of a build report")
    args = parser.parse_args()
    if not args.inputs and not args.compiler:
        parser.error("expected --compiler or --inputs")
    if args.inputs and any((args.emit, args.write_lock, args.cache, args.unit, args.events)):
        parser.error("--inputs only accepts --locked, --compiler and --extension")
    try:
        if args.inputs:
            project = resolve(args.manifest, compiler=args.compiler, extensions=args.extension)
            if args.locked:
                project.verify_lock()
            output = dict(status="not_run", inputs=project.records(), lock=project.lock())
        else:
            result = build(args.manifest, args.compiler, cache=args.cache, locked=args.locked,
                           write_lock=args.write_lock, events=args.events, unit=args.unit,
                           extensions=args.extension)
            output = result.artifacts[args.emit] if args.emit else result.report
            # Keep stdout usable as raw RTL or JSON. Only published builds
            # contribute notices, never input discovery or speculative probes.
            root = args.manifest.resolve().parent
            seen = set()
            for unit in result.report["units"].values():
                for item in unit.get("notices", ()):
                    at = item["at"]
                    source = os.path.normpath(root / item["source"])
                    line = (f'{source}:{at["line"]}:{at["column"]}: '
                            f'NOTICE {item["code"]}: {item["message"]}')
                    if line not in seen:
                        print(line, file=sys.stderr)
                        seen.add(line)
        if isinstance(output, str):
            sys.stdout.write(output)
        else:
            print(json.dumps(output, sort_keys=True, indent=2))
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as error:
        details = dict(status="failed", code="E_TOOL", message=str(error))
        if isinstance(error, ProjectError):
            details.update(code=error.code, **error.context)
        print(json.dumps(details, ensure_ascii=False), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
