"""Replay the coding library, imported callers, controls and mutations."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

from experiments.legacy_release import source as v1_source
from . import cases
from .sweep import sweep
from .runner import EXPLICIT, FAULTS, HERE, LIB, MEMBERS, SHIFT, boundaries, execute
from ..rtl_map.audit import require
from ..stage7d.measure import digest, version
from ..syntax.verify_rtl import ROOT


def inventory():
    paths = [LIB/f"{n}.xum" for n in ("coding", *MEMBERS)]
    paths += [HERE/f"{n}.xum" for n in ("Word", "Select", "Encoder", *EXPLICIT)]
    paths += [HERE/"unknown.sv", *EXPLICIT.values(), SHIFT]
    return {str(p): digest(v1_source(p)) for p in paths}


def plans():
    for case in cases():
        yield case, "group"
        if case.key in FAULTS:
            yield case, "fault"
        if case.name in EXPLICIT:
            yield case, "explicit"


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--orc", type=Path)
    cli.add_argument("--jobs", type=int, choices=range(1, 9), default=3)
    cli.add_argument("--quick", action="store_true")
    cli.add_argument("--compare", action="store_true")
    cli.add_argument("--json", type=Path)
    opts = cli.parse_args()
    exe = opts.compiler.resolve(strict=True)
    orc = opts.orc.resolve(strict=True) if opts.orc else None
    tools = dict(compiler=digest(exe), orc=digest(orc) if orc else None)
    if not opts.quick:
        tools.update(yosys=version("yosys", "-V"), iverilog=version("iverilog", "-V"))
    files = inventory()
    errors = boundaries(exe)
    widths = sweep(exe)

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
    report = dict(sweep=widths, files=files, tools=tools, cases=results, refusals=errors)
    text = json.dumps(report, indent=2, sort_keys=True)+"\n"
    if opts.compare:
        require((ROOT/HERE/"results.json").read_text() == text, "different report")
    if opts.json:
        protected = {exe, orc, *(ROOT/p for p in files), *(v1_source(p) for p in files)}
        if opts.json.resolve().is_relative_to(ROOT/LIB) or opts.json.resolve() in protected:
            cli.error("use a separate report path")
        opts.json.write_text(text)


if __name__ == "__main__":
    main()
