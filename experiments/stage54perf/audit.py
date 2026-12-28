"""Count project reads and per-request index probes separately from timed runs."""
import argparse
from collections import Counter
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest.mock import patch

from xdl_tools.project import digest, resolve
from .__main__ import prepare
from .fixture import LIBS, line, requests, require


def reads(manifest, compiler):
    original = Path.open
    paths = Counter()

    def record(path, *args, **kwargs):
        if path.is_relative_to(manifest.parent):
            paths[path.relative_to(manifest.parent).as_posix()] += 1
        return original(path, *args, **kwargs)

    with patch.object(Path, "open", record):
        project = resolve(manifest, compiler=compiler)
        opening = paths.copy()
        paths.clear()
        project.verify_lock()
        return dict(resolve=opening, verify=paths)


def probes(compiler, directory, leaf, mode):
    _, tasks = requests("exact" if mode == "exact" else "roots", leaf)
    request = tasks["prime"]
    if mode == "override":
        request["libraries"] = LIBS
    result = subprocess.run(["strace", "-qq", "-e", "trace=%file", "-s", "256",
                             compiler, "--session-v1"], cwd=directory, capture_output=True,
                            input=line(request)*2, timeout=15, check=True)
    cold, hot = map(json.loads, result.stdout.splitlines())
    require(cold["ok"] and not cold["plan_reused"] and hot["plan_reused"]
            and hot["trace"] == cold["trace"], mode)
    rows = [r for r in result.stderr.decode().splitlines() if '/ops.xdl"' in r]
    checked = [r for r in rows if "AT_SYMLINK_NOFOLLOW" in r]
    opened = sum(r.startswith("openat(") for r in rows)
    require(opened == 4 and len(checked) == (8 if mode == "roots" else 0), rows)
    return dict(opens=opened, probes=len(checked), missing=sum(" ENOENT " in r for r in checked))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    with TemporaryDirectory() as tmp:
        ctx = prepare(Path(tmp).resolve(), compiler)
        result = dict(compiler=digest(compiler),
                      python={k: reads(ctx[k], compiler) for k in ("pinned", "extension")},
                      session={k: probes(compiler, *ctx["roots"], k) for k in ("exact", "roots", "override")})
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
