"""Run the R7 cache on the N4b CPU and DMA in a fresh Xumi project per policy."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...stage7a.runner import check_hierarchy, invoke, success
from ...stage7d.measure import digest, version
from ..firmware import PROFILES
from ..system import DEFAULT
from . import FAULTS, MODES, prepare
from .audit import audit
from .live import run

CASES = [(m, p) for p in PROFILES for m in MODES]+[(m, "poll") for m in FAULTS]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", default=DEFAULT, type=Path)
    parser.add_argument("--quick", action="store_true", help="poll with both policies and both faults")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    if args.json and args.json.resolve() == compiler:
        parser.error("choose a different report path")
    report = dict(compiler=digest(compiler), version=version(compiler, "--version"), cases={})
    for mode, profile in CASES:
        if args.quick and profile != "poll":
            continue
        key = f"{mode}/{profile}"
        with TemporaryDirectory(prefix="xumi-n4b-r7-") as tmp:
            work = Path(tmp)
            _, graph, opts = prepare(work, mode, profile)
            cmd = [compiler, *opts]
            check_hierarchy(json.loads(success(invoke(work, cmd, "--emit", "ir")))["definitions"], graph)
            rows = run(work, cmd, profile, 5 if mode in FAULTS else 1)
            result = audit(rows, mode, profile)
            result["project_sha256"] = digest(work/"project.json")
            report["cases"][key] = result
            print(key, result["samples"], "exit", result["exit"], result["first_stale"], flush=True)
            del rows
    if digest(compiler) != report["compiler"]:
        raise ValueError("compiler changed")
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
