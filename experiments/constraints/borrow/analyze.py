"""Read the actual latch and continuation paths. Times are ns, printed to 1 fs."""

from math import isclose
import re

from .build import CELLS

SCENES = ("base", "moved", "late", "limit", "unsafe", "wrong", "missing", "cut", "per_edge")
ROLES = ("setup", "hold", "through", "gate_min", "gate_max")
EDGES = ("rise", "fall")
REQUIRED = {f"{role}.{edge}" for role in ROLES for edge in EDGES}
NUMBER = r"(-?\d+\.\d+)"


def require(ok, label):
    if not ok:
        raise ValueError(label)


def close(actual, expected, field):
    # Up to four independently rounded terms in a path sum.
    require(isclose(actual, expected, rel_tol=0, abs_tol=0.000004),
            f"{field}: expected {expected}, got {actual}")


def one(text, pattern):
    found = re.findall(pattern, text, re.M)
    require(len(found) == 1, f"expected one {pattern}, got {len(found)}")
    return found[0]


def read_path(text, level, scene, fall):
    cell, gate = CELLS[level]
    high = level == "high"
    opened = 0 if high else fall
    width = fall if high else 10-fall
    opening, closing = EDGES if high else EDGES[::-1]
    polarity = "positive" if high else "negative"
    require(f"slot0 ({polarity} level-sensitive latch clocked by portgate)" in text, "wrong polarity")
    mode = one(text, r"^Path Group: portgate\nPath Type: (min|max)$")
    early = mode == "min"
    data = text.startswith("d (input port clocked by portgate)\nEndpoint: slot0 ")
    if data:
        role = "hold" if early else "setup"
    else:
        require(text.startswith("slot0 ") and "Endpoint: q (output port clocked by portgate)" in text,
                "changed endpoint")
        role = "through" if "time given to startpoint" in text else "gate_"+mode
    edges = re.findall(r"^ +[\d.]+ +" + NUMBER + r" +clock portgate \((rise|fall) edge\)$", text, re.M)
    if role == "hold":
        expected = [(10 if high else fall, opening), (fall if high else 0, closing)]
    else:
        expected = [(opened, opening), (opened+(10 if not data and not early else 0), opening)]
    require([(float(t), e) for t, e in edges] == expected, f"{role} wrong edges {edges}")
    gate_dir = one(text, rf" ([v^]) slot0/{gate} \({cell}\)$")
    require(gate_dir == ("^" if high != (role == "hold") else "v"), f"{role} wrong latch edge")
    pin = "D" if data else "Q"
    transition = one(text, rf" ([v^]) slot0/{pin} \({cell}\)$")
    edge = "rise" if transition == "^" else "fall"
    slack, status = one(text, r"^ +" + NUMBER + r" +slack \((MET|VIOLATED)\)$")
    slack = float(slack)
    require((slack < 0) == (status == "VIOLATED"), "slack sign")
    row = dict(slack=slack)
    if data:
        delay = 0.25 if early else width+1 if scene in ("late", "unsafe") else 2
        ext = float(one(text, r"^ +" + NUMBER + r" +[\d.]+ [v^] input external delay$"))
        close(ext, delay, "input budget")
        arc, arrival = map(float, one(text, rf"^ +{NUMBER} +{NUMBER} [v^] slot0/D "))
        close(arrival, expected[0][0]+delay+arc, "D arrival")
        if early:
            hold = float(one(text, rf"^ +{NUMBER} +[-\d.]+ +library hold time$"))
            close(slack, arrival-expected[1][0]-hold, "hold against closing edge")
        else:
            actual = float(one(text, rf"^actual time borrow +{NUMBER}$"))
            borrowed, required = map(float, one(text, rf"^ +{NUMBER} +{NUMBER} +time borrowed from endpoint$"))
            if scene in ("limit", "unsafe"):
                cap = float(one(text, rf"^user max time borrow +{NUMBER}$"))
                close(cap, 1 if scene == "limit" else 8, "explicit limit")
            else:
                pulse = float(one(text, rf"^portgate pulse width +{NUMBER}$"))
                setup = float(one(text, rf"^library setup time +{NUMBER}$"))
                cap = float(one(text, rf"^max time borrow +{NUMBER}$"))
                close(pulse, width, "transparent window")
                close(cap, pulse+setup, "natural limit")
            close(actual, min(cap, arrival-opened), "borrowed time")
            close(borrowed, actual, "endpoint debit")
            close(required, opened+actual, "D required time")
            close(slack, required-arrival, "setup slack")
            row.update(cap=cap, borrowed=actual)
    else:
        delay = float(one(text, rf"^ +{NUMBER} +[-\d.]+ +output external delay$"))
        close(delay, 0 if early else -1, "output budget")
        q_arc, q_time = map(float, one(text, rf"^ +{NUMBER} +{NUMBER} [v^] slot0/Q "))
        trace, arrival = map(float, one(text, rf"^ +{NUMBER} +{NUMBER} {re.escape(transition)} q \(out\)$"))
        given = 0
        if role == "through":
            require(not early and f"{transition} slot0/D ({cell})" in text, "wrong continuation")
            given = float(one(text, rf"^ +{NUMBER} +[\d.]+ +time given to startpoint$"))
            row["given"] = given
        close(q_time, opened+given+q_arc, "Q arrival")
        close(arrival, q_time+trace, "output arrival")
        close(slack, (arrival-opened) if early else (opened+9-arrival), "output slack")
    return f"{role}.{edge}", row


def analyze(log, level, scene):
    name = f"{level} {scene}"
    require(log.startswith(f"BEGIN {name}\nPIN slot0/D\nPIN slot0/Q\n")
            and log.endswith(f"END {name}\n"), "stale or incomplete report")
    if scene == "per_edge":
        error = one(log, r"^Error: (.+)$")
        require('wrong # args: should be "set_max_time_borrow limit objects"' in error,
                "unexpected unsupported request")
        return dict(status="unsupported", diagnostic=error)
    require("Error:" not in log, "unexpected tool error")
    require(log.count("Warning:") == (2 if scene == "missing" else 0), "unexpected tool warnings")
    header, *parts = log.split("Startpoint: ")
    fall = 3 if scene == "moved" else 4
    timing = tuple(map(float, one(header, rf"^portgate +{NUMBER} +{NUMBER} +{NUMBER}$")))
    require(timing == (10, 0, fall), f"wrong waveform {timing}")
    rows = {}
    for part in parts:
        key, row = read_path(part, level, scene, fall)
        require(key not in rows, f"duplicate {key}")
        rows[key] = row
    missing = REQUIRED - rows.keys()
    drop = {"missing": ("through", "gate_min", "gate_max"), "cut": ("hold", "setup", "through")}
    expected = {f"{r}.{e}" for r in drop.get(scene, ()) for e in EDGES}
    require(missing == expected, f"missing checks {sorted(missing)} expected {sorted(expected)}")
    for edge in EDGES:
        if not missing:
            close(rows["through."+edge]["given"], rows["setup."+edge]["borrowed"], "borrow conservation")
    failures = {key for key, row in rows.items() if row["slack"] < 0}
    wanted = {"setup.rise", "setup.fall"} if scene in ("late", "limit") else set()
    require(failures == wanted, f"unexpected violations {failures}")
    worst = float(one(log, rf"^worst slack {NUMBER}$"))
    require(abs(worst-min(r["slack"] for k, r in rows.items() if k.split(".")[0] in
                          ("setup", "through", "gate_max"))) <= 0.00501, "wrong max slack summary")
    status = {"unsafe": "unsafe_override", "wrong": "ineffective"}.get(
        scene, "incomplete" if missing else "violated" if failures else "met")
    return dict(status=status, window=fall if level == "high" else 10-fall, checks=rows,
                missing=sorted(missing), worst_max_ns=worst)


def crosscheck(cases, level):
    require(cases.keys() == set(SCENES), "incomplete scenario set")
    for edge in EDGES:
        def setup(scene):
            return cases[scene]["checks"]["setup."+edge]
        limit = setup("base")["cap"]
        close(setup("moved")["cap"]-limit, -1 if level == "high" else 1, "duty response")
        close(setup("late")["cap"], limit, "late-data natural limit")
        require(setup("wrong") == setup("base") and setup("wrong")["borrowed"] > 1,
                "Q selector expected to have no effect")
        require(setup("unsafe")["borrowed"] > cases["base"]["window"] > limit,
                "oversized limit did not expose an unsafe result")
        require(0 < setup("limit")["cap"] < limit < setup("unsafe")["cap"],
                "did not exercise both sides of the natural limit")
        reference = cases["base"]["checks"]["through."+edge]
        for scene in ("late", "limit", "unsafe", "moved"):
            through = cases[scene]["checks"]["through."+edge]
            close(through["slack"]+through["given"], reference["slack"]+reference["given"],
                  f"{scene}: downstream budget conservation")
    for scene in ("missing", "cut", "wrong"):
        for key, row in cases[scene]["checks"].items():
            require(row == cases["base"]["checks"][key], f"{scene}: unrelated change at {key}")
