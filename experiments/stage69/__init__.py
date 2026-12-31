"""Recheck public SG13G2 endpoints and the exact old and new coverage boundaries."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys

from extensions.ihp.sg13g2_v13.engine.dual import endpoints, intent, report
from ..stage57sta.reference import CORNERS, TYP, digest, fingerprint, require
from ..stage61.__main__ import PKG as OLD, invoke
from ..stage67area import HERE as BASE, SOURCE, TOP

HERE = Path("experiments/stage69")
NEW = OLD.with_name("sg13g2_v13")
NAME = "ihp.sg13g2"
COUNTS = {1: (98, 2, 1), 2: (110, 1, 1), 3: (116, 0, 0)}


def load(path):
    return json.loads(path.read_bytes())


def task(args, mode, key, legacy=False, wrong=False):
    package = OLD if legacy else NEW
    lock = "legacy.lock" if legacy != wrong else "current.lock"
    return [sys.executable, "-m", "xumi_tools", "extensions", "--extension", package,
            "--locked", HERE/lock, "--run", NAME+":dual", "--", SOURCE,
            "-P", f"MODE={mode}", "--compiler", args.compiler, "--liberty", args.liberty,
            "--timing", BASE/"budgets.xumt", "--relation", BASE/f"{key}.toml"]


def verify_inventory(mode, proof):
    _, constants, unused = COUNTS[mode]
    require(proof["counts"] == dict(timed=18-constants-unused, constant=constants,
                                    unused=unused, missing=0), "wrong pin counts")
    rows = proof["ports"]
    expected = {"uncertain": "after_reset", "abandoned": "always"}
    static = dict(list(expected.items())[2-constants:])
    require(len(rows) == 18 and {pin: r["valid_from"] for pin, r in rows.items() if r["status"] == "constant"}
            == static and all(rows[k]["value"] == 0 and rows[k]["proof"]["net"] == "0" for k in static),
            "wrong fixed outputs")
    require({pin for pin, r in rows.items() if r["status"] == "unused"} ==
            ({"give_up"} if mode < 3 else set()), "wrong unused input")
    state = proof["removed_registers"]
    if mode == 1:
        key, = state
        source = state[key]
        require(key == rows["uncertain"]["proof"]["register"] == "Recovery.unknown_result[0]"
                and source["initial"] == "unknown" and source["valid_from"] == "after_reset"
                and source["reset"] == "rx_rst" and source["clock"] == "rx_clk" and source["active_high"]
                and all(source["proof"][name]["value"] == 0 for name in ("reset_value", "next")),
                "wrong register invariant")
    else:
        require(not state, "unexpected state removed")
    return sorted(static)


def verify_trial(args, mode, key):
    control = load(BASE/"results.json")["modes"][str(mode)]
    command = task(args, mode, key)
    folder = args.out/f"m{mode}-{key}"
    path = folder/"report.json"
    fresh = invoke([*command, "--out", folder])
    require(invoke([*command, "--verify-report", path]) == fresh, "different rebuild")
    data = load(path)
    require(data["format"] == "xumi-dual-v2" and data["top"] == TOP and data["parameters"] == {"MODE": mode}
            and data["status"] == fresh["status"] == "met" and not data["unresolved"]
            and data["tools"]["xumi"]["sha256"] == digest(args.compiler)
            and data["extension"]["packages"][NAME]["files"] == load(HERE/"current.lock")["packages"][NAME]["files"],
            "wrong public delivery")
    require(all(digest(folder/file) == value for file, value in data["artifacts"].items())
            and all(data["artifacts"][file] == value for file, value in control["mapped"].items())
            and data["artifacts"]["design.sdc"] == control["scenarios"][key]["sdc"], "changed design or SDC")
    pins = verify_inventory(mode, data["endpoint_inventory"])
    require(fresh["ports"] == data["endpoint_inventory"]["counts"], "different summary")
    pairs = data["resources"]["pairs"]
    require(len(pairs) == COUNTS[mode][0] and fingerprint(pairs) == control["endpoints"], "wrong coverage")
    views = {}
    for corner in CORNERS:
        view = data["views"][corner]
        reference = control["scenarios"][key]["views"][corner]
        require(view["unconstrained"] == pins and view["diagnostic"].rstrip() == reference["diagnostic"]
                and view["expected"] == 2*len(pairs) == view["observed"] + view["waived"]
                and view["waived"] == (4 if key == "reviewed" else 0)
                and view["missing"] == view["violations"] == 0
                and fingerprint(view["points"]) == reference["points"]
                and view["worst"] == reference["worst"], "wrong measured paths")
        views[corner] = {k: view[k] for k in ("observed", "waived", "missing", "unconstrained", "diagnostic")}
        views[corner]["points"] = reference["points"]
    return dict(inventory=data["endpoint_inventory"], mapped=control["mapped"], pairs=len(pairs),
                sdc=data["artifacts"]["design.sdc"], views=views)


def cold_start(args):
    pins = dict(tx_rst=1, rx_rst=1, offer=0, freeze=0, take=0, lost=0, give_up=0)
    events = [dict(inputs=dict(pins, tx_clk=tx, rx_clk=rx)) for tx, rx in ((0, 0), (1, 0), (1, 1), (0, 0))]
    vectors = args.out/"cold.jsonl"
    vectors.write_text("".join(json.dumps(e)+"\n" for e in events))
    proc = subprocess.run([args.compiler, SOURCE, "-P", "MODE=1", "--events", vectors, "--known-bits"],
                          capture_output=True, text=True, check=True, timeout=30)
    trace = [json.loads(line) for line in proc.stdout.splitlines()]
    require(trace.pop() == dict(status="ok", events=4, checked=0, engine="interpreter"), "cold events")
    for i, event in enumerate(trace):
        require(event["after"]["uncertain"] == dict(value=0, known=int(i >= 2))
                and event["after"]["abandoned"] == dict(value=0, known=1), "incorrect initial state")
    return {key: [row["after"][key]["known"] for row in trace] for key in ("uncertain", "abandoned")}


def reject(fn, code):
    try:
        fn()
    except ValueError as error:
        require(str(error).startswith(code+":"), (error, code))
        return code
    raise AssertionError(f"expected {code}")


def faults(folder):
    data = load(folder/"report.json")
    graph, meta = load(folder/"design.ir"), load(folder/"design.netmap")
    module = load(folder/"cells.json")["modules"][TOP]
    removed = graph["signals"]["unknown_result"]
    failures = {}

    def inspect(m, g):
        return endpoints.inspect(m, meta, g, *intent.resolve(meta, g, data["relation"]))

    for name, expected in (("reset_value", "E_STATE"), ("next", "E_STATE")):
        changed = deepcopy(graph)
        index = removed[name]
        changed["nodes"][index] = dict(id=index, args=[], op="const", value=1, width=1)
        failures[name] = reject(lambda: inspect(module, changed), expected)
    for pin, value, code in (("abandoned", "1", "E_PORT"), ("effect", "0", "E_PORT"),
                             ("uncertain", "x", "E_PORT"), ("offer", 9999999, "E_PATH")):
        changed = deepcopy(module)
        changed["ports"][pin]["bits"] = [value]
        failures[pin] = reject(lambda: inspect(changed, graph), code)
    corner = TYP
    log = (folder/f"{corner}.log").read_text()
    effective = (folder/f"{corner}.sdc").read_text()
    precise = (folder/f"{corner}.precise.sdc").read_text()

    def parse(text):
        return report.parse(text, effective, data, corner, data["views"][corner]["token"], precise)

    for name, old, new, code in (
        ("wrong_count", "There are 2", "There are 3", "E_COVERAGE"),
        ("same_count", "\n  abandoned\n", "\n  effect\n", "E_COVERAGE"),
        ("repeated", "\n  uncertain\n", "\n  abandoned\n", "E_COVERAGE"),
        ("missing_warning", data["views"][corner]["diagnostic"], "", "E_COVERAGE"),
        ("extra_warning", "REG ", "Warning: unexpected\nREG ", "E_STA"),
        ("missing_check", "\nCHECK ", "\nLOST ", "E_COVERAGE"),
    ):
        require(old in log, f"missing probe {name}")
        failures[name] = reject(lambda: parse(log.replace(old, new, 1)), code)
    return failures
