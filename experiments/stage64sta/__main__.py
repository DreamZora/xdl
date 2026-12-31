"""Rebuild all timing views of the three-module buffered handshake project."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import json
from pathlib import Path
import sys
import tomllib

from experiments.stage57sta.reference import CORNERS, digest, fingerprint, require
from experiments.stage61.__main__ import invoke
from .endpoints import CLOCK, CROSSINGS, PORTS, TX, QUEUE, bus, verify

HERE = Path(__file__).resolve().parent
DESIGN = Path("examples/stage64")
PKG = Path("extensions/ihp/sg13g2")
STATUS = {"related": 0, "reviewed": 0, "unknown": 3, "short": 1, "output": 1, "reset": 1}


def check_view(view, original, key, logical, physical):
    """Check each point by physical pin, logical clock and exception identity."""
    observed, waived, failed = [], [], []
    for i, (point, control) in enumerate(zip(view["points"], original["points"], strict=True)):
        a, b = logical[i // 2]
        start, end = physical[i // 2]
        mode = ("min", "max")[i % 2]
        require((point["start"], point["end"], point["mode"]) == (start, end, mode)
                and (point["launch"], point["capture"]) == (CLOCK[a], CLOCK[b]), point)
        if key == "reviewed" and (a, b) in CROSSINGS:
            require(point["status"] == "waived", (a, b))
            waived.append(point)
            continue
        violated = Decimal(point["slack_ns"]) < 0
        require(point["status"] == ("VIOLATED" if violated else "MET"), point)
        observed.append(point)
        if violated:
            failed.append((a, b, mode))
        if key == "short":
            continue
        edited = (key == "reset" and a == "tx_rst" and mode == "max"
                  or key == "output" and b in bus("queued", 2) and mode == "min")
        require((point != control) == edited, f"{key}: unexpected path delta at {a}, {b}, {mode}")

    require(view["expected"] == 154 == len(observed)+len(waived)
            and view["observed"] == len(observed) and view["waived"] == len(waived)
            and view["violations"] == len(failed), "wrong coverage")
    violations = Counter(mode for a, b, mode in failed)
    if key == "reset":
        require(set(failed) == {("tx_rst", b, "max") for b in TX}, failed)
    elif key == "output":
        require(set(failed) == {(a, b, "min") for a, b in zip(QUEUE, bus("queued", 2))}, failed)
    elif key == "short":
        require(violations.keys() == {"max"}, violations)
    else:
        require(not failed, failed)
    worst = {mode: min((row for row in observed if row["mode"] == mode),
                       key=lambda row: Decimal(row["slack_ns"])) for mode in ("min", "max")}
    require(worst == view["worst"], "wrong minimum slack")
    return dict(observed=len(observed), waived=len(waived), violations=dict(violations),
                worst=worst, points_sha256=fingerprint(view["points"]))


def exercise(args):
    out = args.out
    out.mkdir(parents=True)
    lock = out/"xumi.lock"
    invoke([args.compiler, "--extension", PKG, "--emit", "extension-lock", "-o", lock])
    task = [sys.executable, "-m", "xumi_tools", "extensions", "--extension", PKG, "--locked", lock,
            "--run", "ihp.sg13g2:dual", "--", DESIGN/"BufferedMeter.xum", "--lib", DESIGN/"EventQueue.xum",
            "--lib", "examples/stage61/Toggle.xum", "--compiler", args.compiler, "--liberty", args.liberty]

    base = DESIGN/"budgets.xumt"
    related = DESIGN/"related.toml"
    reviewed = DESIGN/"reviewed.toml"
    clock_text = related.read_text()
    timing = base.read_text()
    queue, = (line for line in timing.splitlines() if "output queued " in line)

    def edit(name, text):
        path = out/name
        path.write_text(text)
        return path

    short = edit("short.xumt", timing.replace("10ns", "0.5ns").replace("20ns", "1ns"))
    load = edit("output.xumt", timing.replace(queue, queue.replace("-0.05ns", "-1.5ns")))
    unknown = edit("unknown.toml", "".join(line.replace('"related"', '"unknown"')
                                           for line in clock_text.splitlines(keepends=True)
                                           if not line.startswith("reason")))
    late = edit("reset.toml", clock_text.replace('max_ns = "0.2"', 'max_ns = "10"', 1))

    def command(key):
        budget = {"short": short, "output": load}.get(key, base)
        relation = {"reviewed": reviewed, "unknown": unknown, "reset": late}.get(key, related)
        return [*task, "--timing", budget, "--relation", relation]

    def rebuild(key):
        cmd = command(key)
        folder = out/key
        brief = invoke([*cmd, "--out", folder], STATUS[key])
        report = json.loads((folder/"report.json").read_bytes())
        require(invoke([*cmd, "--verify-report", folder/"report.json"], STATUS[key]) == brief, key)
        require(report["status"] == brief["status"] and report["top"] == "BufferedMeter"
                and report["relation"] == tomllib.loads(cmd[-1].read_text())
                and report["timing_files"] == [{"file": str(cmd[-3]), "sha256": digest(cmd[-3])}]
                and report["checks"]["ram"] == "absent"
                and set(report["views"]) == set(CORNERS), key)
        require(all(digest(folder/f) == h for f, h in report["artifacts"].items()), key)
        return report

    with ThreadPoolExecutor(3) as pool:
        records = dict(zip(STATUS, pool.map(rebuild, STATUS), strict=True))
    first = records["related"]
    module = json.loads((out/"related/cells.json").read_bytes())["modules"]["BufferedMeter"]
    logical = verify(first["resources"], module)
    physical = first["resources"]["pairs"]
    files = {key: first["artifacts"][key] for key in ("mapped.v", "cells.json")}
    cases = {}
    for key, rec in records.items():
        require(all(rec["artifacts"][path] == sha for path, sha in files.items())
                and all(rec[k] == first[k] for k in ("resources", "sources", "liberty", "tools", "extension"))
                and {p: v["clock"] for p, v in rec["ports"].items()} ==
                    {p: clk for clk, names in PORTS.items() for p in names}, "different mapped design")
        require(len(rec["unresolved"]) == (2 if key == "unknown" else 0), key)
        views = {c: check_view(rec["views"][c], first["views"][c], key, logical, physical) for c in CORNERS}
        cases[key] = dict(status=rec["status"], views=views, unresolved=rec["unresolved"],
                          timing=rec["timing_files"][0]["sha256"], relation=rec["relation_sha256"],
                          sdc=rec["artifacts"]["design.sdc"])

    faults = {}
    missing = edit("missing.xumt", timing.replace(queue, ""))
    wrong = edit("clock.xumt", timing.replace(queue, queue.replace("tx_clk", "rx_clk")))
    local = edit("local.toml", reviewed.read_text().replace("BufferedMeter.link.req",
                                                           "BufferedMeter.queue.count[0]"))
    for key, budget, relation, code in (("missing", missing, related, "E_BUDGET"),
                                        ("wrong_clock", wrong, related, "E_CROSSING"),
                                        ("queue_waiver", base, local, "E_WAIVER")):
        faults[key] = invoke([*task, "--timing", budget, "--relation", relation, "--out", out/key], 2, code)
        require(not (out/key).exists(), f"partial output {key}")

    delivered = out/"related/cells.json"
    before = delivered.read_bytes()
    confirm = [*command("related"), "--verify-report", out/"related/report.json"]
    try:
        delivered.write_bytes(before + b"\n")
        faults["edited_cells"] = invoke(confirm, 2, "E_STALE")
    finally:
        delivered.write_bytes(before)
    require(invoke(confirm)["status"] == "met", "delivery not restored")
    return dict(cases=cases, artifacts=files, errors=faults, resources=first["resources"], tools=first["tools"],
                sources=first["sources"], models=first["liberty"], extension_sha256=fingerprint(first["extension"]))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("compiler", "liberty", "out"):
        cli.add_argument("--"+name, type=Path, required=True)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    result = exercise(args)
    (args.out/"results.json").write_text(json.dumps(result, indent=2, sort_keys=True)+"\n")
    if args.compare:
        old = json.loads((HERE/"results.json").read_bytes())
        old["tools"]["xumi"]["sha256"] = result["tools"]["xumi"]["sha256"]
        require(old == result, "changed buffered timing evidence")
    for name, case in result["cases"].items():
        print(name, case["status"], [v["violations"] for v in case["views"].values()])


if __name__ == "__main__":
    main()
