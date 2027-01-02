"""Independent SDF-to-pin arithmetic; no device table or compiler at this step."""
import json
from pathlib import Path

from frames import check
from measuring import PERIOD, samples
from verify import verify

ROOT = Path("/native")
PREDICTED = {"slow": (12383, 28050), "fast": (14020, 26684)}


def folder(case):
    return ROOT/case/"delivery"


def reference(case, angle, measurement, kind):
    early = kind == "hold"
    side = 0 if early else 2
    pad = measurement["registers"]["pad"]
    launch = measurement["clock_pad"][side]+pad["clock"][side]
    tcq = pad["tcq"][side]
    budget = -30 if early else 125
    raw = launch+tcq
    predicted = PERIOD//2 + (raw+budget if early else -raw-budget)
    check(predicted == PREDICTED[angle][int(early)], "SDF original data")
    if case == "tight" and not early:
        budget = 12509
        predicted = PERIOD//2 - raw - budget
        check(predicted == (-1 if angle == "slow" else 1636), "one-ps violation")
    if case in ("actual", "board"):
        predicted, budget = None, 0
    if case == "absent" or (case == "slow_only_min" and angle == "slow" and not early) or (
            case == "fast_only_max" and angle == "fast" and early):
        tcq = None
    owns = tcq is not None and case not in ("board", "withdrawn", "wrong", "detour")
    if not owns:
        predicted = None
    return launch, tcq, budget, owns, predicted


def verify_endpoint(case, angle, measurement, row, cells, sites, layout, routes):
    kind, path = row["check"], row["path"]
    measured = case in ("actual", "board")
    check(row["launch_rising"] and row["capture_rising"] == measured and path["class"] == "output",
          "clock edge")
    start, end = path["from"], path["to"]
    source, target = cells[start], cells[end]
    a, b = (sites[layout["sites"][i]] for i in (start, end))
    check((source["name"], target["name"], a["mode"], b["mode"], b["pad"]) ==
          ("pad", "led", "receiver_pad", "put", "23"), "placed output")
    net = source["outputs"]["Q"]
    check(net == target["inputs"]["I"], "register to output")
    switched = case == "detour"
    check((a["pins"]["q"] != b["pins"]["p"]) == switched and
          len(layout["routes"][str(net)]) == int(switched), "physical conductor")
    route, = path["routes"]
    check(routes[route] == ([11, 19] if switched else [0, 0]), "route measurements")
    launch, tcq, budget, owns, expected = reference(case, angle, measurement, kind)
    check(path["launch_ps"] == launch and int(path["external_ps"]) == budget, "clock or output reference")
    first, last = path["arcs"]
    check(first == {"cell":start, "kind":"tcq", "delay_ps":tcq, "from":"CLK", "to":"Q"},
          "tcq source")
    arc = {"cell":end, "kind":"comb", "delay_ps":0 if owns else None, "from":"I", "to":"PAD"}
    if owns:
        arc["included_in_tcq"] = {"mode":"receiver_pad", "cell":start, "pin":"q"}
    check(last == arc, case+" "+angle+" "+kind+" physical attribution")
    gap = row["missing"] or ""
    check(("unconstrained output led" in gap) == measured and
          ("missing tcq pad.CLK->Q" in gap) == (tcq is None) and
          ("missing comb led.I->PAD" in gap) == (not owns), "coverage reasons")
    actual = None if row["slack_ps"] is None else int(row["slack_ps"])
    check(actual == expected and bool(gap) == (expected is None), case+" "+angle+" "+kind+" slack")
    return dict(owned=owns, tcq_available=tcq is not None, slack_ps=actual)


def main():
    placed, samples_by_grade = samples()
    baseline = verify("board", samples_by_grade, placed)
    check(all((r["known"], r["missing"]) == (104, 60) for r in baseline.values()), "original checks")
    unchanged = {}
    result = {}
    for case in ("board", "actual", "window", "tight", "withdrawn", "wrong", "absent",
                 "slow_only_min", "fast_only_max", "detour", "restored"):
        if case == "restored":
            for name in ("image.bit", "layout.json", "circuit.json", "report.json"):
                check((folder(case)/name).read_bytes() == (folder("actual")/name).read_bytes(),
                      "restoration: "+name)
            continue
        root = folder(case)
        for name in ("circuit.json", "image.bit", "layout.json"):
            if name == "layout.json" and case == "detour":
                continue
            check((root/name).read_bytes() == (folder("board")/name).read_bytes(), "hardware identity")
        report = json.loads((root/"report.json").read_text())
        cells = json.loads((root/"circuit.json").read_text())["cells"]
        layout = json.loads((root/"layout.json").read_text())
        sites = report["device_bindings"]["sites"]
        scenarios = report["timing_analysis"]["scenarios"]
        check(report["board"] == "not_run" and report["timing"] == "not_verified" and
              scenarios["status"] == "incomplete", "incomplete timing")
        check(scenarios["corners"].keys() == samples_by_grade.keys(), "corner set")
        result[case] = {}
        for angle, data in scenarios["corners"].items():
            checks = data["checks"]
            internal = [r for r in checks if r["endpoint"] != "led"]
            check(len(checks) == 164 and len(internal) == 162 and
                  unchanged.setdefault(angle, internal) == internal, "non-output checks altered")
            ends = {}
            for row in checks:
                if row["endpoint"] == "led":
                    ends[row["check"]] = verify_endpoint(case, angle, samples_by_grade[angle], row, cells,
                                                         sites, layout, data["routes_ps"])
            check(ends.keys() == {"setup", "hold"}, "output checks")
            check(data["negative_slack"] == int(case == "tight" and angle == "slow"), "negative slack")
            check(data["missing"] == 58+sum(v["slack_ps"] is None for v in ends.values()), "unknown count")
            result[case][angle] = dict(**ends, missing=data["missing"])
    print(json.dumps(dict(cases=result, restored=True, unchanged_per_corner=162)))


if __name__ == "__main__":
    main()
