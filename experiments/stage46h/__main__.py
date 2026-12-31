"""Check the general full products, both original projects and their migrations."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

from . import cases
from .runner import APPS, FAULTS, HERE, LIB, boundaries, execute, paths, source, source_digests
from ..evidence_output import new_report, save_report
from ..rtl_map.audit import require
from ..stage7d.measure import digest, version
from ..syntax.verify_rtl import ROOT


def inventory():
    files = {HERE/"Native.xdl", *paths("Products", False)}
    for name in APPS:
        for baseline in (True, False):
            files.update(paths(name, baseline))
    return source_digests(files)


def plans():
    for case in cases():
        yield case, "group"
        if case.key in FAULTS:
            yield case, "fault"
        if case.name in APPS:
            yield case, "baseline"


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--orc", type=Path)
    cli.add_argument("--jobs", type=int, choices=range(1, 9), default=3)
    cli.add_argument("--quick", action="store_true")
    cli.add_argument("--compare", action="store_true")
    cli.add_argument("--json", type=new_report)
    opts = cli.parse_args()
    exe = opts.compiler.resolve(strict=True)
    orc = opts.orc.resolve(strict=True) if opts.orc else None
    tools = dict(compiler=digest(exe), orc=digest(orc) if orc else None)
    if not opts.quick:
        tools.update(yosys=version("yosys", "-V"), iverilog=version("iverilog", "-V"))
    files = inventory()
    errors = boundaries(exe)

    def check(plan):
        case, variant = plan
        key = f"{case.key}/{variant}"
        try:
            result = execute(exe, orc, case, variant, opts.quick)
        except Exception as exc:
            raise RuntimeError(f"{key}: {exc}") from exc
        print(key, result["samples"], result["engines"], flush=True)
        return key, result

    with ThreadPoolExecutor(max_workers=opts.jobs) as pool:
        results = dict(pool.map(check, plans()))
    require(files == inventory() and tools["compiler"] == digest(exe)
            and (not orc or tools["orc"] == digest(orc)), "inputs changed during replay")
    report = dict(files=files, tools=tools, cases=results, refusals=errors)
    text = json.dumps(report, indent=2, sort_keys=True)+"\n"
    if opts.compare:
        require(source(HERE/"results.json").decode() == text, "different report")
    if opts.json:
        if opts.json.resolve().is_relative_to(ROOT/LIB):
            cli.error("use a separate report path")
        save_report(opts.json, text)


if __name__ == "__main__":
    main()
