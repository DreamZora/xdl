"""Replay both mask designs, actual callers and the already revealed cross-check."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from shutil import copytree, copyfile
from tempfile import TemporaryDirectory

from experiments.evidence_output import new_report, save_report
from ...stage78lang.replay import digest, require
from ..hold import __main__ as revealed
from . import DEFAULT, HERE, ROOT, WIDTHS
from .clients import CLIENTS, client
from .replay import FORMATS, binding, component, diagnostics

TREE = HERE / "optimization"
ARCHIVE = HERE / "results.json"


def old_holdout(exe, root):
    # Already disclosed when the improved mux was written. No longer independent.
    with TemporaryDirectory() as tmp:
        library = copytree(DEFAULT, Path(tmp) / "recheck")
        copyfile(root / "std/XMaskMerge.xdl", library / "std/XMaskMerge.xdl")
        checks = revealed.run(exe, library)
    previous = json.loads(revealed.ARCHIVE.read_text())
    for key in ("samples", "verified_faults", "range_diagnostic"):
        require(checks[key] == previous[key], key)
    results = {}
    for case, data in checks["cases"].items():
        original = previous["cases"][case]
        if case in ("library", "mask"):
            require(data["notices"] == original["notices"] and data["source"] == original["source"], case)
            results[case] = data["hardware"]
        else:
            require(data == original, case)
    return results


def checked_width(exe, root, w):
    with TemporaryDirectory() as tmp:
        return component(Path(tmp), exe, root, w)


def application(exe, orc, roots, name):
    records = {}
    for label, root in roots.items():
        with TemporaryDirectory() as tmp:
            records[label] = client(Path(tmp), exe, orc, root, name, explicit=label == "frozen")
    item = records["frozen"]
    other = records["tree"]
    for key in ("vectors", "samples", "observations", "fault"):
        require(item[key] == other[key], (name, key))
    require(item["library"]["source"] == other["library"]["source"], name)
    item["frozen"] = item.pop("library")
    item["tree"] = other["library"]
    return item


def run(exe, orc, root, tree, jobs):
    roots = dict(frozen=root, tree=tree)
    compilers = [digest(exe), digest(orc)]
    results = dict(compilers=compilers, formats=list(FORMATS), modules={}, cases={}, clients={})
    for name, path in roots.items():
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            results["modules"][name] = binding(work, exe, HERE / "Unit.xum", path)
            errors = diagnostics(work, exe, path)
            require(results.setdefault("diagnostics", errors) == errors, errors)
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        apps = {name: pool.submit(application, exe, orc, roots, name) for name in CLIENTS}
        holdout = pool.submit(old_holdout, exe, tree)
        tasks = {width: {label: pool.submit(checked_width, exe, path, width)
                         for label, path in roots.items()} for width in WIDTHS}
        for w, pair in tasks.items():
            item = pair["frozen"].result()
            tree = pair["tree"].result()
            keys = ("costs", "lut_x_loss", "export_bytes", "signals")
            diff = dict(frozen={k: item.pop(k) for k in keys}, tree={k: tree.pop(k) for k in keys})
            require(item == tree, w)
            print("W", w, "V generic", *(v["costs"]["v"]["combinational"] for v in diff.values()),
                  flush=True)
            results["cases"][str(w)] = {**item, **diff}
        results["already_revealed"] = holdout.result()
        for name, task in apps.items():
            results["clients"][name] = task.result()
    require(compilers == [digest(exe), digest(orc)], "compiler changed during checks")
    return results


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--compiler", type=Path, default=ROOT / "target/release/xumi")
    p.add_argument("--orc", type=Path)
    p.add_argument("--library-root", type=Path, default=DEFAULT)
    p.add_argument("--optimized-root", type=Path, default=TREE)
    p.add_argument("--jobs", type=int, choices=range(1, 5), default=2)
    p.add_argument("--write", type=new_report, metavar="NEW_FILE")
    args = p.parse_args()
    data = run(args.compiler.resolve(strict=True), (args.orc or args.compiler).resolve(strict=True),
               args.library_root.resolve(strict=True), args.optimized_root.resolve(strict=True), args.jobs)
    if args.write:
        require(DEFAULT == args.library_root.resolve() and TREE == args.optimized_root.resolve(),
                "archive only the two fixed candidates")
        save_report(args.write, json.dumps(data, indent=2, sort_keys=True) + "\n")
    else:
        old = json.loads(ARCHIVE.read_text())
        old["compilers"] = data["compilers"]
        require(old == data, "archived results differ")
    cases = data["cases"].values()
    print("per design", sum(x["count"] for x in cases), "component samples,",
          sum(x["unknown"] for x in cases), "with unknowns,",
          sum(c["observations"] for c in data["clients"].values()), "caller observations")


if __name__ == "__main__":
    main()
