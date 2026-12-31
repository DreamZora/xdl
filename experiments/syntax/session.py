"""Re-read an explicit Xumi project on each JSON line, reusing checked definitions."""

import argparse
import json
from pathlib import Path
import sys

from .outputs import TARGETS
from .project import Project


def request(project, source, libraries, line):
    options = json.loads(line)
    if not isinstance(options, dict) or options.keys() - {"params", "emit"}:
        raise ValueError("E_REQUEST: expected an object with optional params and emit")
    params = options.get("params", {})
    mode = options.get("emit", "check")
    modes = ("check", *TARGETS, "ir", "signature")
    if not isinstance(params, dict) or mode not in modes:
        raise ValueError(f"E_REQUEST: expected parameter object and one of {modes}")
    build = project.build_files(source, libraries, params)
    result = {"ok": True, "top": build.top, "rebuilt": build.rebuilt, "reused": build.reused}
    if mode in TARGETS:
        result[mode] = build.rtl(target=mode)
    elif mode in ("ir", "signature"):
        result[mode] = json.loads(build.ir() if mode == "ir" else build.signature())
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("--lib", type=Path, action="append", default=[], metavar="FILE")
    args = cli.parse_args()
    project = Project()
    failed = False
    for line in sys.stdin:
        try:
            result = request(project, args.source, args.lib, line)
        except (ValueError, OSError) as exc:
            result = {"ok": False, "error": str(exc)}
            failed = True
        print(json.dumps(result), flush=True)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
