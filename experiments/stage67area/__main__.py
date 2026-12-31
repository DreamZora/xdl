"""Rebuild three specializations and time the unedited SG13G2 netlists."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
from types import SimpleNamespace
import sys
import tomllib

from extensions.ihp.sg13g2.engine.clockpaths.__main__ import run, snapshot
from extensions.ihp.sg13g2.engine.dual import intent, report
from extensions.ihp.sg13g2.engine.timing import LIBRARIES, TYPICAL, mapping, settings
from extensions.ihp.sg13g2.engine.timing.sg13g2 import LIBRARY_PREFIX
from xumi_tools.project.targets import resolve
from ..stage57sta.reference import CORNERS, digest, fingerprint, require
from ..stage61.__main__ import PKG, invoke
from ..stage65sta.timing import cost
from . import HERE, SOURCE, TOP, resources
from . import state


def constant_warning(log, classification):
    """Split the exact check_setup observation before parsing timed paths."""
    pins = sorted(k for k, v in classification.items() if v != "unused_input")
    if not pins:
        return "", log
    prefix = "There is 1 unconstrained endpoint." if len(pins) == 1 else "There are 2 unconstrained endpoints."
    expected = ["Warning: "+prefix, *("  "+p for p in pins)]
    lines = log.splitlines(keepends=True)
    end = 2+len(expected)
    require([s.rstrip("\n") for s in lines[2:end]] == expected and lines[end].startswith("Clock "),
            "unexpected STA diagnostic or endpoint list")
    return "\n".join(expected), "".join(lines[:2]+lines[end:])


def rejected_changes(mode, netlist, meta, graph, data):
    failures = {}
    bad = deepcopy(netlist)
    bad["netnames"]["prepared"]["bits"] = bad["netnames"]["committed"]["bits"]
    try:
        resources(mode, bad, graph, meta, deepcopy(data))
    except ValueError as error:
        require("E_STATE" in str(error), error)
        failures["merged_alias"] = str(error)
    else:
        raise AssertionError("shared Q not detected")
    if mode < 3:
        bad = deepcopy(netlist)
        bad["ports"]["abandoned"]["bits"] = ["1"]
        try:
            resources(mode, bad, graph, meta, deepcopy(data))
        except ValueError as error:
            require("not zero: abandoned" == str(error), error)
            failures["wrong_constant"] = str(error)
        else:
            raise AssertionError("constant change not detected")
    return failures


def trial(args, mode, key):
    name = f"m{mode}-{key}"
    folder = args.out/name
    folder.mkdir()
    relation = HERE/f"{key}.toml"
    budget = HERE/"budgets.xumt"
    param = f"MODE={mode}"
    command = [sys.executable, "-m", "xumi_tools", "extensions", "--extension", PKG, "--locked",
               args.out/"xumi.lock", "--run", "ihp.sg13g2:dual", "--", SOURCE, "-P", param,
               "--compiler", args.compiler, "--liberty", args.liberty, "--timing", budget,
               "--relation", relation]
    public = folder/"public"
    if mode == 3:
        brief = invoke([*command, "--out", public])
        require(invoke([*command, "--verify-report", public/"report.json"]) == brief, name)
        outcome = brief["status"]
    else:
        port = "uncertain" if mode == 1 else "abandoned"
        outcome = invoke([*command, "--out", public], 2, f"E_PORT: {port}")
        require(not public.exists(), "partial report")

    config = SimpleNamespace(compiler=args.compiler, source=SOURCE, params=[param], timing=[str(budget)],
                             library=[], lib=[])
    meta, graph, sources, tools = snapshot(config, folder)
    clocks, chains, ports = intent.resolve(meta, graph, tomllib.loads(relation.read_text()))
    data = dict(top=TOP, clocks=clocks, chains=chains, ports=ports,
                settings=settings(resolve(PKG/"target.toml").lock()))
    libraries = {c: args.liberty/(LIBRARY_PREFIX+c+".lib") for c in CORNERS}
    require({c: digest(path) for c, path in libraries.items()} == LIBRARIES, "different corner data")
    (folder/"map.lib").write_bytes(libraries[TYPICAL].read_bytes())
    (folder/"map.ys").write_text(mapping.script(TOP))
    run("yosys", "-s", "map.ys", cwd=folder)
    netlist = json.loads((folder/"cells.json").read_bytes())["modules"][TOP]
    work, partition = resources(mode, netlist, graph, meta, data)
    partition["rejections"] = rejected_changes(mode, netlist, meta, graph, data)
    data["resources"] = work
    (folder/"design.sdc").write_text(intent.sdc(data))
    files = {k: digest(folder/k) for k in ("design.sdc", "cells.json", "mapped.v", "map.ys", "design.rtlil")}
    if mode == 3:
        original = json.loads((public/"report.json").read_bytes())
        require(outcome == "met" and all(files[k] == original["artifacts"][k] for k in files),
                "public mapping differs")
    views = {}
    for corner, path in libraries.items():
        (folder/"view.lib").write_bytes(path.read_bytes())
        token, script = report.program(data, corner, files)
        (folder/f"{corner}.tcl").write_text(script)
        log = run("sta", "-no_init", "-no_splash", "-exit", f"{corner}.tcl", cwd=folder)
        (folder/f"{corner}.log").write_text(log)
        effective, precise = [(folder/(k+".sdc")).rename(folder/f"{corner}.{k}.sdc").read_text()
                              for k in ("effective", "precise")]
        warning, paths = constant_warning(log, partition["inactive"])
        view = report.parse(paths, effective, data, corner, token, precise)
        view["diagnostic"] = warning
        require(view["expected"] == 2*len(work["pairs"]) and not view["violations"]
                and view["waived"] == (4 if key == "reviewed" else 0), name)
        if mode == 3:
            require(view["points"] == original["views"][corner]["points"], "STA evidence differs")
        views[corner] = view
    require(all(digest(folder/k) == v for k, v in files.items()), "changed mapped inputs")
    data["views"] = views
    (folder/"observations.json").write_text(json.dumps(data, indent=2, sort_keys=True)+"\n")
    return dict(public=outcome, files=files, tools=tools, sources=sources, partition=partition,
                data=data, cost=cost(args.liberty, [data])[TOP])


def exercise(args):
    args.out.mkdir(parents=True)
    lock = args.out/"xumi.lock"
    invoke([args.compiler, "--extension", PKG, "--emit", "extension-lock", "-o", lock])
    with ThreadPoolExecutor(3) as pool:
        cases = [(m, key) for m in (1, 2, 3) for key in ("related", "reviewed")]
        records = dict(zip(cases, pool.map(lambda pair: trial(args, *pair), cases), strict=True))
    base = records[1, "related"]
    result = dict(extension=fingerprint(json.loads(lock.read_bytes())), tools=base["tools"],
                  sources=base["sources"], libraries=LIBRARIES, budgets=digest(HERE/"budgets.xumt"), modes={})
    for m in (1, 2, 3):
        ref = records[m, "related"]
        data = ref["data"]
        mapped = {k: v for k, v in ref["files"].items() if k != "design.sdc"}
        scenarios = {}
        for key in ("related", "reviewed"):
            row = records[m, key]
            require(all(row[k] == base[k] for k in ("tools", "sources"))
                    and all(row[k] == ref[k] for k in ("partition", "cost", "public"))
                    and all(row["files"][k] == v for k, v in mapped.items()), key)
            views = {}
            for c, view in row["data"]["views"].items():
                for p, q in zip(view["points"], data["views"][c]["points"], strict=True):
                    if p["status"] == "waived":
                        require(key == "reviewed" and q["launch"] != q["capture"], "wrong cut")
                    else:
                        require(p == q and Decimal(p["slack_ns"]) >= 0, p)
                rx = min((p for p in view["points"] if p["mode"] == "max"
                          and p["launch"] == p["capture"] == "rx_clk"), key=lambda p: Decimal(p["slack_ns"]))
                views[c] = dict(observed=view["observed"], waived=view["waived"], diagnostic=view["diagnostic"],
                                rx_setup=rx,
                                worst=view["worst"], points=fingerprint(view["points"]))
            scenarios[key] = dict(relation=digest(HERE/f"{key}.toml"), views=views,
                                  sdc=row["files"]["design.sdc"])
        work = data["resources"]
        module = json.loads((args.out/f"m{m}-related/cells.json").read_bytes())["modules"][TOP]
        truth = state.exercise(m, module, ref["partition"]["cells"], args.liberty)
        result["modes"][str(m)] = dict(public=ref["public"], partition=ref["partition"], cost=ref["cost"],
                                      mapped=mapped, truth=truth, cells=work["cells"], pairs=len(work["pairs"]),
                                      endpoints=fingerprint(work["pairs"]), scenarios=scenarios)
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("compiler", "liberty", "out"):
        cli.add_argument("--"+name, type=Path, required=True)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    data = exercise(args)
    (args.out/"results.json").write_text(json.dumps(data, indent=2, sort_keys=True)+"\n")
    if args.compare:
        expected = json.loads((HERE/"results.json").read_bytes())
        expected["tools"]["xumi"]["sha256"] = data["tools"]["xumi"]["sha256"]
        require(data == expected, "different SG13G2 observations")
    for mode, row in data["modes"].items():
        print(mode, row["public"], row["pairs"], row["cost"])


if __name__ == "__main__":
    main()
