"""Compare the buffered and retained designs on the same locked toolchain."""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import json
from pathlib import Path
import re
import sys
import tomllib

from extensions.ihp.sg13g2.engine.timing.sg13g2 import LIBRARIES, LIBRARY_PREFIX
from ..stage57sta.reference import CORNERS, digest, fingerprint, require
from ..stage61.__main__ import PKG, invoke
from ..stage64map import DFF
from . import edits
from .paths import CHAINS, CLOCK, CROSSINGS, PORTS, TOP, verify

HERE = Path(__file__).resolve().parent
PROJECT = Path("examples/stage65")
CONTROL = Path("examples/stage64")
CASES = ("related", "reviewed", "late")


def summary(view, base, case, pairs, physical):
    observed, waived, failed = [], [], []
    for i, (p, q) in enumerate(zip(view["points"], base["points"], strict=True)):
        start, end = pairs[i//2]
        mode = ("min", "max")[i%2]
        require([p["start"], p["end"]] == physical[i//2] and p["mode"] == mode
                and (p["launch"], p["capture"]) == (CLOCK[start], CLOCK[end]), p)
        if case == "reviewed" and (start, end) in CROSSINGS:
            require(p["status"] == "waived", p)
            waived.append(p)
            continue
        observed.append(p)
        if case == "late" and start == "tx_restart" and mode == "max":
            delta = Decimal(q["slack_ns"]) - Decimal(p["slack_ns"])
            require(abs(delta - Decimal("9.8")) <= Decimal("0.000003")
                    and Decimal(p["slack_ns"]) < 0 and p["status"] == "VIOLATED", p)
            failed.append(end)
        else:
            require(p == q and Decimal(p["slack_ns"]) >= 0 and p["status"] == "MET", p)
    require(view["expected"] == 402 == len(observed)+len(waived)
            and view["observed"] == len(observed) and view["waived"] == len(waived)
            and view["violations"] == len(failed) == (10 if case == "late" else 0), case)
    worst = {mode: min((p for p in observed if p["mode"] == mode),
                       key=lambda p: Decimal(p["slack_ns"])) for mode in ("min", "max")}
    require(worst == view["worst"], "wrong worst paths")
    return dict(observed=len(observed), waived=len(waived), failed_max=sorted(failed), worst=worst,
                points_sha256=fingerprint(view["points"]))


def cost(libs, records):
    # Only the three pinned Liberty files are accepted. Read their literal cell areas.
    kinds = set().union(*(r["resources"]["cells"] for r in records))
    area = None
    for corner in CORNERS:
        path = libs/(LIBRARY_PREFIX+corner+".lib")
        require(digest(path) == LIBRARIES[corner], "wrong cost model")
        rows = re.findall(r"^  cell \((\w+)\) \{\s+area : ([0-9.]+);", path.read_text(), re.M)
        values = {name: Decimal(a) for name, a in rows if name in kinds}
        require(values.keys() == kinds and (area is None or area == values), "different cell area tables")
        area = values
    result = {}
    for rec in records:
        cells = rec["resources"]["cells"]
        estimate = sum(n*area[name] for name, n in cells.items())
        result[rec["top"]] = dict(registers=cells[DFF], gates=sum(cells.values())-cells[DFF],
                                   total=sum(cells.values()), liberty_area=str(estimate),
                                   slack_ns={c: {m: p["slack_ns"] for m, p in rec["views"][c]["worst"].items()}
                                             for c in CORNERS})
    return result


def build(compiler, libs, out):
    lock = out/"xumi.lock"
    invoke([compiler, "--extension", PKG, "--emit", "extension-lock", "-o", lock])
    task = [sys.executable, "-m", "xumi_tools", "extensions", "--extension", PKG, "--locked", lock,
            "--run", "ihp.sg13g2:dual", "--"]
    timing = (PROJECT/"budgets.xumt").read_text()
    line, = (x for x in timing.splitlines() if "input tx_restart " in x)
    late = out/"late.xumt"
    late.write_text(timing.replace(line, line.replace("max 0.2ns", "max 10ns")))

    def rebuild(case):
        control = case == "control"
        top, project = ("BufferedMeter", CONTROL) if control else (TOP, PROJECT)
        relation = project/("reviewed.toml" if case == "reviewed" else "related.toml")
        budget = late if case == "late" else project/"budgets.xumt"
        extra = [] if control else ["--lib", PROJECT/"RestartFence.xum"]
        command = [*task, project/(top+".xum"), "--lib", CONTROL/"EventQueue.xum",
                   "--lib", "examples/stage61/Toggle.xum", *extra, "--compiler", compiler,
                   "--liberty", libs, "--relation", relation, "--timing", budget]
        folder = out/case
        status = int(case == "late")
        brief = invoke([*command, "--out", folder], status)
        path = folder/"report.json"
        report = json.loads(path.read_bytes())
        require(invoke([*command, "--verify-report", path], status) == brief, case)
        require(report["format"] == "xumi-dual-v1" and report["top"] == top and not report["unresolved"]
                and report["status"] == brief["status"] == ("violated" if status else "met")
                and report["relation"] == tomllib.loads(relation.read_text())
                and report["timing_files"] == [{"file": str(budget), "sha256": digest(budget)}]
                and report["liberty"] == LIBRARIES and report["checks"]["ram"] == "absent"
                and set(report["views"]) == set(CORNERS), case)
        require(all(digest(folder/k) == h for k, h in report["artifacts"].items()), case)
        for clock, period in (("tx_clk", 10), ("rx_clk", 20)):
            waveform = report["clocks"][clock]
            source, = waveform["sources"]
            require(source["file"] == str(budget) and not waveform["generated"]
                    and waveform["rising"] == "0" and waveform["falling"] == str(period//2)
                    and waveform["period"] == str(period), waveform)
        return report

    with ThreadPoolExecutor(3) as pool:
        cases = ("control", *CASES)
        records = dict(zip(cases, pool.map(rebuild, cases), strict=True))
    ref, control = records["related"], records["control"]
    control_path = HERE.parent/"stage64sta/results.json"
    archived = json.loads(control_path.read_bytes())
    require(control["resources"] == archived["resources"]
            and all(control["artifacts"][k] == v for k, v in archived["artifacts"].items())
            and all(fingerprint(control["views"][c]["points"]) ==
                    archived["cases"]["related"]["views"][c]["points_sha256"] for c in CORNERS)
            and all(control[k] == ref[k] for k in ("tools", "extension", "liberty", "settings")),
            "baseline drift")
    netlist = json.loads((out/"related/cells.json").read_bytes())
    resources = ref["resources"]
    pairs, cells, links = verify(resources, netlist["modules"][TOP])
    artifacts = {f: ref["artifacts"][f] for f in ("mapped.v", "cells.json")}
    scenarios = {}
    for key in CASES:
        rec = records[key]
        require(all(rec["artifacts"][k] == v for k, v in artifacts.items())
                and all(rec[k] == ref[k] for k in ("resources", "tools", "extension", "sources", "settings"))
                and {k: v["clock"] for k, v in rec["ports"].items()} ==
                    {p: CLOCK[p] for group in PORTS.values() for p in group}, key)
        chains = {tuple(chain["cells"]) for chain in rec["chains"]}
        require(len(rec["chains"]) == 6 and chains == {tuple(cells[k] for k in chain) for chain in CHAINS}
                and all(ch["waived"] == (key == "reviewed") for ch in rec["chains"]), key)
        views = {c: summary(rec["views"][c], ref["views"][c], key, pairs, resources["pairs"]) for c in CORNERS}
        scenarios[key] = dict(status=rec["status"], views=views, timing=rec["timing_files"][0]["sha256"],
                              relation=rec["relation_sha256"], sdc=rec["artifacts"]["design.sdc"])
    faults = {k: edits.exercise(out/k, libs, records[k], cells) for k in ("related", "reviewed")}
    evidence = dict(cases=scenarios, cuts=faults, resources=resources, files=artifacts, tools=ref["tools"],
                    models=LIBRARIES, sources=ref["sources"], settings=ref["settings"],
                    extension_sha256=fingerprint(ref["extension"]), baseline=digest(control_path),
                    cost=cost(libs, (control, ref)))
    return evidence, netlist, cells, links
