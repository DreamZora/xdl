"""Run the cross-domain tests or materialize a standalone project for inspection."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shlex
import subprocess

from ..evidence import read_json
from ..evidence_output import new_report, save_report
from ..rtl_map.audit import require
from ..stage6a.oracle import vectors_text
from ..stage7d.measure import digest
from ..syntax.verify_rtl import ROOT
from . import REVISION, bus, video
from .runner import FAULTS, materialize, run

ARCHIVE = Path(__file__).with_name("results.json")


def projects():
    for suite in (bus, video):
        for top, variants in suite.VARIANTS.items():
            for v in (*variants, *(variant for name, variant in FAULTS if name == top)):
                yield suite, top, v


def collect(binary, jit, quick, jobs):
    report = dict(compiler=digest(binary), runs={}, coverage={})
    if jit:
        report["orc"] = digest(jit)
    if not quick:
        report["tools"] = {cmd: subprocess.check_output([cmd, "-V"], text=True,
                           stderr=subprocess.STDOUT).splitlines()[0] for cmd in ("iverilog", "yosys")}

    def trial(entry):
        return run(*entry, binary, jit, quick)

    entries = list(projects())
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        for (_, top, variant), (result, coverage) in zip(entries, pool.map(trial, entries), strict=True):
            require(report["coverage"].setdefault(top, coverage) == coverage, "inconsistent workload")
            key = top+"."+variant
            report["runs"][key] = result
            print(key, result["edges"], result["interpreter"], flush=True)
    require(digest(binary) == report["compiler"] and (not jit or digest(jit) == report["orc"]),
            "compiler changed during run")
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=ROOT / "target/release/xumi")
    cli.add_argument("--orc", type=Path)
    cli.add_argument("--jobs", type=int, default=3)
    cli.add_argument("--quick", action="store_true", help="skip hardware tools")
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--compare", action="store_true")
    mode.add_argument("--json", type=new_report)
    mode.add_argument("--export", nargs=2, metavar=("TOP.VARIANT", "NEW_DIR"))
    args = cli.parse_args()
    if args.export:
        key, dest = args.export
        cases = {top+"."+v: (module, top, v) for module, top, v in projects()}
        if key not in cases:
            cli.error("choose one of "+", ".join(cases))
        work = Path(dest).resolve()
        work.mkdir(parents=True)
        case, cmd, _, _, _, _ = materialize(work, *cases[key])
        (work / "vectors.jsonl").write_text(vectors_text(case))
        print("cd", shlex.quote(str(work)), "&&",
              shlex.join([str(args.compiler.resolve()), *cmd, "--sim", "vectors.jsonl"]))
        return
    if args.compare and args.quick:
        cli.error("--compare requires all hardware tools")
    result = collect(args.compiler.resolve(), args.orc and args.orc.resolve(), args.quick, args.jobs)
    if args.json:
        save_report(args.json, json.dumps(result, indent=2, sort_keys=True)+"\n")
    if args.compare:
        expected = read_json(REVISION, ARCHIVE.relative_to(ROOT))
        if not args.orc:
            del expected["orc"]
            for row in expected["runs"].values():
                del row["orc"]
        else:
            expected["orc"] = result["orc"]
        require(result == dict(expected, compiler=result["compiler"]), "46g results differ")


if __name__ == "__main__":
    main()
