"""Matrix driver for the frozen two-mode design."""
import argparse
import json
from pathlib import Path
import shutil
from tempfile import mkdtemp

from ...stage7d.measure import digest, version
from ...stage10 import FORMATS, ROOT
from ...stage10.__main__ import record
from . import CORNERS, HERE, LIMITS, MODES, envelope, require
from .analysis import clean, native, save, summarize
from .faults import probes, read_log, reject
from .measure import measure
from .setup import prepare_project


def analyze(work, views, report, fmt, mapping, output, cost):
    runs, tables, summary, cross = {}, {}, {}, {}
    folder = work / fmt
    output.mkdir()
    record(output / "mapping.json", mapping)
    shutil.copyfile(folder / "mapped.v", output / "mapped.v")

    def collect(mode, label, bindings, **opts):
        require(label not in runs, "stale label")
        result, runs[label], cost["sta_ns"][label] = measure(folder, mapping, report, views, mode, label, bindings, **opts)
        return result

    for mode in LIMITS:
        for corner in CORNERS:
            label = mode + "-" + corner.split("_")[0]
            observed = collect(mode, label, {corner: corner})[corner]
            summary[label] = summarize(observed)
            tables.update({(mode, corner, *k): point for k, point in observed.items()})
    grid = clean(tables)
    save(output, tables)
    for mode in MODES:
        for order, corners in (("forward", CORNERS), ("reverse", CORNERS[::-1])):
            label = mode + "-" + order
            joint = collect(mode, label, {c: c for c in corners})
            cross[label] = dict(matched=sum(len(joint[c]) for c in CORNERS),
                                without_corner=native(mode, tables, joint))
        # Retain a full path for each actual violating view.
        witness = min((k for k in grid if k[0] == mode), key=lambda k: grid[k].slack)
        _, corner, start, finish, kind = witness
        aliases = mapping["aliases"]
        a = aliases[start]["launch"] if start in aliases else start
        b = aliases[finish]["capture"] if finish in aliases else finish
        data = (folder / f"{mode}-forward.log").read_text().split(f"VIEW {corner}\n", 1)[1]
        key = f"CHECK {a} {b} {kind}\n"
        body = data.split(key, 1)[1].split("CHECK ", 1)[0].split("ENDVIEW ", 1)[0]
        (output / f"{mode}.txt").write_text(key + body.rstrip()+"\n")
    faults = probes(collect, tables, grid, folder, mapping, runs)
    totals = summarize(grid)
    totals["tied"] = sum(1 for _, tied in envelope(grid).values() if len(tied) > 1)
    return dict(summary=summary, joint=cross, faults=faults, totals=totals, runs=runs), tables


def verify(archive, current):
    def files(folder):
        return {p.relative_to(folder): digest(p) for p in folder.rglob("*") if p.is_file()
                and p.name != "report.json"}

    require(files(archive) == files(current), "artifacts differ from archive")
    left, right = [json.loads((p / "report.json").read_text()) for p in (archive, current)]
    for r in (left, right):
        del r["tools"]["compiler"]
    require(left == right, "report differs from archive")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=ROOT / "target/release/xumi")
    cli.add_argument("--libs", type=Path, required=True)
    cli.add_argument("--out", type=Path, default=ROOT / "target/timing-modes")
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    args.out.mkdir(exist_ok=True, parents=True)
    compiler = args.compiler.resolve(strict=True)
    root = Path(mkdtemp(dir=args.out.resolve(), prefix="run-"))
    print("Raw files", root, flush=True)
    output = root / "evidence"
    output.mkdir()
    tools = dict(compiler=digest(compiler), sta=version("sta", "-version"),
                 iverilog=version("iverilog", "-V"), yosys=version("yosys", "-V"),
                 abc=digest(Path(shutil.which("yosys-abc"))))
    work, views, report, mapped, costs = prepare_project(root, compiler, args.libs.resolve(), output)
    require(tools["sta"] == report["driver"]["sta_version"], "wrong OpenSTA version")
    report.update(stage="L2", clock="ideal", parasitics="none extracted", tools=tools)
    full = {}
    for fmt in FORMATS:
        report[fmt], full[fmt] = analyze(work, views, report, fmt, mapped[fmt], output / fmt, costs[fmt])
        totals = report[fmt]["totals"]
        print(fmt, totals["observed"], "checks. Violations", totals["max"]["violations"],
              "max,", totals["min"]["violations"], "min.", flush=True)
    require(full["v"] == full["rtlil"], "different path times between implementations")
    report["foreign_map"] = reject(lambda: read_log(
        work / "rtlil/speed-forward.log", report["v"]["runs"]["speed-forward"], mapped["v"]), "identity")
    require(digest(compiler) == tools["compiler"], "compiler changed")
    record(root / "times.json", costs)
    record(output / "report.json", report)
    if args.compare:
        verify(HERE / "evidence", output)
        print("Archive reproduced")
