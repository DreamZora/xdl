"""Rebuild stage 101 timing reports with an explicitly selected compiler and library."""
import argparse
from collections import Counter
from decimal import Decimal
import json
from pathlib import Path
import sys

from experiments.constraints.controls import __main__ as controls
from experiments.stage57sta.reference import CORNERS, fingerprint, require
from experiments.stage61.__main__ import invoke
from experiments.stage61inventory.test_inventory import oracle
from experiments.stage69 import BASE, HERE as PREVIOUS, NEW as LEGACY, SOURCE, cold_start, load, verify_inventory
from . import faults
from .inputs import BOARD, DESIGN, SOURCES, failures, inputs, validate

HERE = Path("experiments/stage101/timing")
PACKAGE = Path("extensions/ihp/sg13g2_v131")


def command(args, task, package=PACKAGE, lock=HERE/"sg13g2.lock"):
    return [sys.executable, "-m", "xumi_tools", "extensions", "--extension", package, "--locked", lock,
            "--run", "ihp.sg13g2:"+task, "--", "--compiler", args.compiler, "--liberty", args.liberty]


def check_pins(folder, record):
    net = load(folder/"cells.json")["modules"]["EventMeter"]
    bits = {bit: f"{name}[{i}]" for name, row in net["netnames"].items()
            if name in ("accepted", "delivered") or name.startswith("link.")
            for i, bit in enumerate(row["bits"])}
    cells = {key: bits[cell["connections"]["Q"][0]] for key, cell in net["cells"].items()
             if cell["type"] == "sg13g2_dfrbpq_1"}
    require(len(cells) == 12, "expected twelve physical state bits")
    for name, signal in cells.items():
        entry, = record["resources"]["aliases"][name]
        require(entry["signal"] == "EventMeter."+signal, entry)
    pairs = {}
    for a, b in record["resources"]["pairs"]:
        pairs[a, b] = (cells[a[:-2]] if a.endswith("/Q") else a, cells[b[:-2]] if b.endswith("/D") else b)
    require(len(pairs) == 62 and Counter(pairs.values()) == Counter(oracle(True)), "equations disagree")
    return pairs


def check_view(name, view, pairs, base):
    waivers = {("link.req[0]", "link.xumi$arrived$meta[0]"),
               ("link.ack[0]", "link.xumi$confirmed$meta[0]")} if name == "reviewed" else set()
    expected = {(a, b, mode) for a, b in pairs for mode in ("min", "max")}
    require(view["expected"] == len(view["points"]) == len(expected)
            and view["observed"] == 124-2*len(waivers) and view["waived"] == 2*len(waivers)
            and not view["missing"], name)
    for item, control in zip(view["points"], base["points"], strict=True):
        a, b, mode = (item[k] for k in ("start", "end", "mode"))
        expected.remove((a, b, mode))
        source, sink = pairs[a, b]
        if (source, sink) in waivers:
            require(item["status"] == "waived", item)
        elif ((name == "setup" and source == "tx_rst" and mode == "max")
              or (name == "hold" and "/" not in b and mode == "min")):
            require(item["status"] == "VIOLATED" and Decimal(item["slack_ns"]) < 0, item)
        else:
            require(item == control and item["status"] == "MET" and Decimal(item["slack_ns"]) >= 0, item)
    require(view["violations"] == {"setup": 6, "hold": 10}.get(name, 0), view["violations"])
    return {k: view[k] for k in ("observed", "waived", "violations", "missing")} | {
        "worst_ns": {mode: row["slack_ns"] for mode, row in view["worst"].items()}}


def meters(args):
    root = args.out
    dual = command(args, "dual")
    unknown = root/"unknown.toml"
    unknown.write_text((DESIGN/"unknown.toml").read_text().partition("[resets.")[0])
    summary = {}
    for name in (*SOURCES, "merged", "reviewed", "unknown", "setup", "hold"):
        project = inputs(root/name, name)
        scene = {"reviewed": BOARD/"reviewed.toml", "unknown": unknown}.get(name, BOARD/"related.toml")
        folder = root/name/"sta"
        cmd = [*dual, *project, "--relation", scene]
        code = {"unknown": 3, "setup": 1, "hold": 1}.get(name, 0)
        brief = invoke([*cmd, "--out", folder], code)
        data = load(folder/"report.json")
        require(data["status"] == brief["status"] == {0: "met", 1: "violated", 3: "unresolved"}[code]
                and len(data["unresolved"]) == (2 if code == 3 else 0), name)
        if not summary:
            first, reference = folder, data
        if name == "merged":
            merged = project
            invoke([*cmd, "--verify-report", folder/"report.json"])
        pairs = check_pins(folder, data)
        require((folder/"mapped.v").read_bytes() == (first/"mapped.v").read_bytes(), name)
        if name in (*SOURCES, "merged", "unknown"):
            for suffix in ("design.sdc", *(f"{k}.precise.sdc" for k in CORNERS)):
                require((folder/suffix).read_bytes() == (first/suffix).read_bytes(), suffix)
        summary[name] = dict(sources=validate(folder, name), status=data["status"], views={
            c: check_view(name, data["views"][c], pairs, reference["views"][c]) for c in CORNERS})

    errors = failures(root, args.compiler, merged)
    relation = ["--relation", BOARD/"related.toml"]
    legacy = command(args, "dual", LEGACY, PREVIOUS/"current.lock")
    invoke([*legacy, *merged, *relation, "--out", root/"old"])
    for name, task, code in (
            ("old_lock", [*command(args, "dual", PACKAGE, PREVIOUS/"current.lock"), *merged, *relation],
             "changed extension lock"),
            ("old_report", [*dual, *merged, *relation, "--verify-report", root/"old/report.json"], "E_STALE"),
            ("duplicate_reset", [*dual, *merged, "--relation", DESIGN/"related.toml"], "E_BUDGET"),
            ("missing_port", [*dual, *inputs(root/"missing", "missing"), *relation], "E_BUDGET")):
        if name != "old_report":
            task.extend(["--out", root/"bad"])
        errors[name] = invoke(task, 2, code)
        require(not (root/"bad").exists(), name)
    invoke([*legacy, *merged, *relation, "--verify-report", root/"old/report.json"])
    return dict(tools=reference["tools"], cases=summary, errors=errors)


def additional_tasks(args):
    """Exercise every consumer of the shared readback rules, including equal min/max."""
    tasks = {"single": ("timing", ["examples/stage10/PipeAdd.xum", "--timing", "examples/stage10/p10.xumt",
                                   "--timing", "examples/stage10/ports.xumt"], 82),
             "generated": ("clockpaths", ["examples/clocks/level.xum", "--timing",
                                          "experiments/stage24/generated.xumt", "--relation",
                                          "experiments/stage24/generated.toml",
                                          *(x for c in CORNERS for x in ("--corner", c))], 4)}
    same = args.out/"equal.xumt"
    same.write_text(Path("examples/stage10/ports.xumt").read_text().replace("max 0.2ns", "max 0.1ns"))
    tasks["equal"] = ("timing", [*tasks["single"][1][:-1], same], 82)
    totals = {}
    for name, (task, files, count) in tasks.items():
        folder = args.out/name
        brief = invoke([*command(args, task), *files, "--out", folder])
        require(set(brief["views"]) == set(CORNERS)
                and all(v["observed"] == count for v in brief["views"].values()), name)
        totals[name] = dict(observed=count*len(CORNERS), status=brief["status"])
    return totals


def constants(args):
    """Check every dynamic pair against the independent stage 67 per-mode measurement."""
    totals = {}
    for mode in (1, 2, 3):
        base = load(BASE/"results.json")["modes"][str(mode)]
        for relation in ("related", "reviewed"):
            key = f"mode{mode}-{relation}"
            folder = args.out/key
            invoke([*command(args, "dual"), SOURCE, "-P", f"MODE={mode}", "--timing", BASE/"budgets.xumt",
                    "--relation", BASE/f"{relation}.toml", "--out", folder])
            data = load(folder/"report.json")
            inventory = data["endpoint_inventory"]
            pins = verify_inventory(mode, inventory)
            totals[key] = dict(counts=inventory["counts"], observed=0, waived=0)
            for corner in CORNERS:
                view = data["views"][corner]
                reference = base["scenarios"][relation]["views"][corner]
                require(view["unconstrained"] == pins and view["missing"] == view["violations"] == 0
                        and view["worst"] == reference["worst"]
                        and fingerprint(view["points"]) == reference["points"]
                        and view["waived"] == (4 if relation == "reviewed" else 0), (key, corner))
                totals[key]["observed"] += view["observed"]
                totals[key]["waived"] += view["waived"]
    return dict(cold_known=cold_start(args), cases=totals)


def control_pins(args):
    work = (args.out/"controls").resolve()
    work.mkdir()
    results = controls.measure(work, args.compiler.resolve(), controls.libraries(args.liberty.resolve()))
    require(results == load(controls.HERE/"results.json"), "control obligations changed")
    return dict(checks=results["checks"], sources=results["sources"],
                slacks_ns={k: {case: value["slack_ns"][case] for case in ("base", "release", "gate")}
                           for k, value in results["corners"].items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("compiler", "liberty", "out"):
        parser.add_argument("--"+key, type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True)
    records = meters(args)
    records["mutations"] = {key: faults.run(args.out/key/"sta", args.liberty, args.out/"changes")
                            for key in ("merged", "reviewed")}
    records["other_tasks"] = additional_tasks(args)
    records["constant_pins"] = constants(args)
    records["control_pins"] = control_pins(args)
    output = args.out/"results.json"
    output.write_text(json.dumps(records, indent=2, sort_keys=True)+"\n")
    print(output)


if __name__ == "__main__":
    main()
