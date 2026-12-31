"""Rebuild the complete two-clock fixture from explicit package and project inputs."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
import tomllib

from experiments.stage57sta.reference import CORNERS, digest, require
from extensions.ihp.sg13g2.engine.timing.common import identity

HERE = Path(__file__).resolve().parent
PKG = Path("extensions/ihp/sg13g2")
DESIGN = Path("examples/stage61")
STATUSES = {"related": 0, "reviewed": 0, "unknown": 3, "partial": 3, "setup": 1, "hold": 1}


def invoke(command, status=0, error=None):
    r = subprocess.run(command, text=True, capture_output=True, timeout=90)
    require(r.returncode == status, (command, r.returncode, status, r.stderr[:500]))
    if error:
        require(error in r.stderr and not r.stdout, (error, r.stderr))
        return error
    return json.loads(r.stdout) if r.stdout else None


def summary(record, key):
    resources = record["resources"]
    pairs = resources["pairs"]
    ports = record["ports"]
    require(len(pairs) == len({tuple(pair) for pair in pairs}) == 62 and len(ports) == 12,
            "wrong fixture coverage")
    require(len(resources["registers"]) == 12 and len(record["chains"]) == 2,
            "wrong state or synchronizer count")
    views = {}
    for corner in CORNERS:
        points = record["views"][corner]["points"]
        require([(p["start"], p["end"], p["mode"]) for p in points]
                == [(a, b, m) for a, b in pairs for m in ("min", "max")], "incomplete view")
        waived = [p for p in points if p["status"] == "waived"]
        require(len(waived) == {"reviewed": 4, "partial": 2}.get(key, 0)
                and all(p["launch"] != p["capture"] for p in waived), "bad waiver")
        measured = [p for p in points if p["status"] != "waived"]
        counts = Counter(p["mode"] for p in measured if p["status"] == "VIOLATED")
        require(all((float(p["slack_ns"]) < 0) == (p["status"] == "VIOLATED")
                    for p in measured), "wrong violation flag")
        views[corner] = dict(points_sha256=identity(points), violations=dict(counts),
                             observed=len(measured), waived=len(waived), worst={
                                 mode: min((p for p in measured if p["mode"] == mode),
                                           key=lambda p: float(p["slack_ns"]))
                                 for mode in ("min", "max")})
    return dict(status=record["status"], unresolved=record["unresolved"], views=views,
                sdc=record["artifacts"]["design.sdc"], mapped=record["artifacts"]["mapped.v"])


def exercise(args):
    out = args.out
    out.mkdir(parents=True)
    lock = out/"xumi.lock"
    invoke([args.compiler, "--extension", PKG, "--emit", "extension-lock", "-o", lock])
    run = [sys.executable, "-m", "xumi_tools", "extensions", "--extension", PKG, "--locked", lock,
           "--run", "ihp.sg13g2:dual", "--"]
    project = [DESIGN/"EventMeter.xum", "--lib", DESIGN/"Toggle.xum"]
    task = [*run, *project, "--compiler", args.compiler, "--liberty", args.liberty]
    base = DESIGN/"budgets.xumt"
    normal = DESIGN/"related.toml"
    text = base.read_text()
    (out/"setup.xumt").write_text(text.replace("10ns", "0.5ns").replace("20ns", "1ns"))
    (out/"hold.xumt").write_text(text.replace("-0.05ns", "-1.5ns"))
    async_text = (DESIGN/"reviewed.toml").read_text()
    (out/"partial.toml").write_text(async_text.replace(', "EventMeter.link.req -> EventMeter.link.xumi$arrived$meta"', ""))
    unrelated = [*task, "--timing", base, "--relation", normal]
    check = [*unrelated, "--verify-report", out/"related/report.json"]

    def design(key):
        spec = out/"partial.toml" if key == "partial" else DESIGN/f"{key}.toml"
        command = [*task, "--timing", out/f"{key}.xumt" if key in ("hold", "setup") else base,
                   "--relation", normal if key in ("hold", "setup") else spec]
        brief = invoke([*command, "--out", out/key], STATUSES[key])
        record = json.loads((out/key/"report.json").read_bytes())
        require(brief["status"] == record["status"] and set(record["views"]) == set(CORNERS), key)
        require(all(digest(out/key/path) == value for path, value in record["artifacts"].items()), key)
        require(record["relation"] == tomllib.loads(command[-1].read_text()), key)
        return record

    with ThreadPoolExecutor(3) as pool:
        records = dict(zip(STATUSES, pool.map(design, STATUSES), strict=True))
    cases = {k: summary(v, k) for k, v in records.items()}
    reference = records["related"]
    for key, rec in records.items():
        require(rec["resources"] == reference["resources"]
                and cases[key]["mapped"] == cases["related"]["mapped"], key)
        if key in ("partial", "unknown", "reviewed"):
            for name in CORNERS:
                for point, expected in zip(rec["views"][name]["points"], reference["views"][name]["points"], strict=True):
                    require(point["status"] == "waived" or point == expected, f"{key}: path changed")
    invoke(check)
    bad = out/"bad"

    def reject(command, code):
        result = invoke([*command, "--out", bad], 2, code)
        require(not bad.exists(), "partial failure delivery")
        return result

    faults = {}
    for key, file, code in (("async_reset", "examples/clocks/level.xum", "reset recovery/removal"),
                            ("ram", "examples/storage/ram.xum", "memory timing arcs")):
        faults[key] = reject([*run, file, "--compiler", args.compiler, "--liberty", args.liberty,
                              "--relation", normal], code)
    for key, relation, code in (
            ("missing_reset", normal.read_text().partition("[resets.rx_rst]")[0], "E_BUDGET"),
            ("wrong_reset_clock", normal.read_text().replace('clock = "tx_clk"', 'clock = "rx_clk"'), "E_RESET"),
            ("unreviewed", normal.read_text().replace('kind = "related"', 'kind = "unknown"'), "E_RELATION"),
            ("bad_cut", async_text.replace("xumi$arrived$meta", "arrived"), "E_WAIVER")):
        path = out/f"{key}.toml"
        path.write_text(relation)
        faults[key] = reject([*task, "--timing", base, "--relation", path], code)
    no_offer = out/"missing.xumt"
    no_offer.write_text("\n".join(line for line in text.splitlines() if "offer" not in line))
    faults["missing_io"] = reject([*task, "--timing", no_offer, "--relation", normal], "E_BUDGET")
    raw = out/"reset.xumt"
    raw.write_text("timing for EventMeter { input tx_rst relative rising(tx_clk) min 0.1ns max 0.2ns }\n")
    faults["l0_reset"] = invoke([args.compiler, *project, "--timing", base, "--timing", raw,
                                  "--emit", "timing"], 1, "E_TIMING_TARGET")
    for file in ("design.sdc", "report.json", CORNERS[0]+".log"):
        path = out/"related"/file
        before = path.read_bytes()
        after = before.replace(b"set_input_transition 0.1 ", b"set_input_transition 0.1000001 ", 1) \
            if file == "design.sdc" else before[:-8]
        require(after != before, file)
        path.write_bytes(after)
        try:
            faults[file] = invoke(check, 2, "E_STALE")
        finally:
            path.write_bytes(before)
    invoke(check)
    return dict(cases=cases, errors=faults, resources=reference["resources"], tools=reference["tools"],
                package=reference["extension"], models=reference["liberty"], sources=reference["sources"],
                budgets=reference["timing_files"], relations={k: digest(DESIGN/f"{k}.toml")
                                                           for k in ("related", "unknown", "reviewed")})


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("compiler", "liberty", "out"):
        cli.add_argument("--"+key, type=Path, required=True)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    report = exercise(args)
    (args.out/"results.json").write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")
    if args.compare:
        old = json.loads((HERE/"results.json").read_bytes())
        old["tools"]["xumi"]["sha256"] = report["tools"]["xumi"]["sha256"]
        require(old == report, "changed dual-clock evidence")
    for key, case in report["cases"].items():
        print(key, case["status"], sum(v["observed"] for v in case["views"].values()))


if __name__ == "__main__":
    main()
