"""Compare both layouts under related and explicitly reviewed asynchronous clocks."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
import tomllib

from extensions.ihp.sg13g2_v13.engine.dual import report
from ..stage57sta.reference import CORNERS, digest, fingerprint, require
from ..stage61.__main__ import invoke
from ..stage64sta.__main__ import check_view
from . import BASE, DESIGN, HERE, LAYOUTS, PKG, PREVIOUS, TOP, constants, logical, simulate, validate
from .faults import reject, rerun, structural

CASES = ("related", "reviewed")
ARCHIVE = HERE/"results.json"


def build(args, layout, case, lock):
    folder = args.out/f"layout{layout}-{case}"
    relation = BASE/f"{case}.toml"
    base = [sys.executable, "-m", "xumi_tools", "extensions", "--extension", PKG,
            "--locked", lock, "--run", "ihp.sg13g2:dual", "--", *DESIGN, "--compiler",
            args.compiler, "--liberty", args.liberty, "--relation", relation, "-P"]
    task = [*base, f"LAYOUT={layout}"]
    path = folder/"report.json"
    brief = invoke([*task, "--out", folder])
    require(invoke([*task, "--verify-report", path]) == brief, "delivery differs")
    stale = invoke([*base, f"LAYOUT={3-layout}", "--verify-report", path], 2, "E_STALE")
    record = json.loads(path.read_bytes())
    table = record["endpoint_inventory"]
    require(record["format"] == "xumi-dual-v2" and record["top"] == TOP
            and record["parameters"] == {"LAYOUT": layout}
            and record["relation"] == tomllib.loads(relation.read_text())
            and record["relation_sha256"] == digest(relation)
            and record["timing_files"] == [dict(file=str(DESIGN[-1]), sha256=digest(DESIGN[-1]))]
            and record["status"] == brief["status"] == "met" and not record["unresolved"]
            and brief["ports"] == table["counts"] and set(record["views"]) == set(CORNERS)
            and all(digest(folder/f) == sha for f, sha in record["artifacts"].items()),
            "wrong case or delivery")
    module = json.loads((folder/"cells.json").read_bytes())["modules"][TOP]
    validate(layout, module, table)
    labels = logical(layout, record["resources"], module)
    cuts = rerun(folder, module, record, args.liberty, folder.with_name(folder.name+"-cut"))
    return record, labels, dict(stale=stale, cuts=cuts, sdc=digest(folder/"design.sdc"),
                                relation=record["relation_sha256"])


def trial(args, layout, old_lock, lock):
    old = args.out/f"old{layout}"
    previous = invoke([sys.executable, "-m", "xumi_tools", "extensions", "--extension", PREVIOUS,
                       "--locked", old_lock, "--run", "ihp.sg13g2:dual", "--", *DESIGN, "--compiler",
                       args.compiler, "--liberty", args.liberty, "--relation", BASE/"related.toml",
                       "-P", f"LAYOUT={layout}", "--out", old], 2, "E_PORT: queued")
    require(not old.exists(), "partial report from old package")
    cases = {case: build(args, layout, case, lock) for case in CASES}
    control, labels, _ = cases["related"]
    folder = args.out/f"layout{layout}-related"
    module = json.loads((folder/"cells.json").read_bytes())["modules"][TOP]
    faults = structural(layout, folder, module, control)
    files = {name: control["artifacts"][name] for name in ("mapped.v", "cells.json", "design.rtlil")}
    names = sorted(constants(layout))
    warning = (f"Warning: There are {len(names)} unconstrained endpoints.\n"
               + "".join(f"  {pin}\n" for pin in names))
    baseline = json.loads((HERE.parent/"stage64sta/results.json").read_bytes())["cases"]
    measurements = {}
    for case, (record, _, result) in cases.items():
        folder = args.out/f"layout{layout}-{case}"
        require(all(control[k] == record[k] for k in ("endpoint_inventory", "resources", "tools", "sources",
                    "extension", "timing_files", "liberty")) and
                all(record["artifacts"][name] == sha for name, sha in files.items()), "different mapping")
        views = {}
        for corner in CORNERS:
            view = record["views"][corner]
            log = (folder/f"{corner}.log").read_text()
            require(view["diagnostic"] == warning and view["unconstrained"] == names and view["missing"] == 0
                    and log.count("Warning:") == log.count(warning) == 1, "unexpected check_setup block")
            # Substitute a dynamic bit for a constant, preserving the count.
            bad = log.replace("  "+names[0]+"\n", f"  queued[{LAYOUTS[layout].index('q0')}]\n", 1)
            code = reject(lambda: report.parse(bad, (folder/f"{corner}.sdc").read_text(), record,
                          corner, view["token"], (folder/f"{corner}.precise.sdc").read_text()), "E_COVERAGE")
            checked = check_view(view, control["views"][corner], case, labels, control["resources"]["pairs"])
            # Restore just the queue bit number for a direct comparison
            # with the original 64 physical observations and waivers.
            original = [point | {"end": labels[i//2][1]} if point["end"].startswith("queued[")
                        else point for i, point in enumerate(view["points"])]
            normalized = fingerprint(original)
            require(normalized == baseline[case]["views"][corner]["points_sha256"],
                    "64 baseline differs after restoring queue bit numbers")
            views[corner] = dict(**checked, substituted_warning=code, normalized=normalized)
        measurements[case] = dict(**result, views=views)
    common = dict(tools=control["tools"], sources=control["sources"], models=control["liberty"],
                  budget=control["timing_files"][0]["sha256"], extension=fingerprint(control["extension"]))
    return common, dict(previous=previous, simulation=simulate(args.compiler, args.out, layout),
                        inventory=control["endpoint_inventory"], artifacts=files, faults=faults,
                        warning=warning, cases=measurements, resources=control["resources"])


def exercise(args):
    args.out.mkdir(parents=True)
    locks = []
    for package, key in ((PREVIOUS, "legacy"), (PKG, "current")):
        lock = args.out/f"{package.name}.lock"
        invoke([args.compiler, "--extension", package, "--emit", "extension-lock", "-o", lock])
        require(lock.read_bytes() == (HERE.parent/"stage69"/f"{key}.lock").read_bytes(),
                f"unexpected {key} package lock")
        locks.append(lock)
    with ThreadPoolExecutor(2) as pool:
        (first, a), (second, b) = pool.map(lambda n: trial(args, n, *locks), LAYOUTS)
    require(first == second, "different build provenance")
    return dict(**first, locks={p.name: digest(p) for p in locks}, layouts={"1": a, "2": b})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("compiler", "liberty", "out"):
        parser.add_argument("--"+flag, type=Path, required=True)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    result = exercise(args)
    (args.out/"results.json").write_text(json.dumps(result, sort_keys=True, indent=2)+"\n")
    if args.compare:
        expected = json.loads(ARCHIVE.read_bytes())
        expected["tools"]["xumi"] = result["tools"]["xumi"]
        require(expected == result, "parameterized multi-file timing results differ")
    print("69 multi: 2 layouts, 26104 events, 12 views, 1824 measured checks, 24 waived")


if __name__ == "__main__":
    main()
