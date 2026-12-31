"""Rebuild the expected notifications, simulator results and per-window comparisons offline."""
import argparse
from functools import cache
import json
from math import ceil
from pathlib import Path
from statistics import median

from xumi_tools.coverage import require
from ..editor.test_server import span
from ..stage86accept import HOLDOUT
from ..stage90reuse import CPU, INPUTS, LEAF, PROGRAM, ROUNDS, WORKSPACE, starts, tree
from ..stage90reuse.review import compare, read
from . import (BLOCKS, FAILURE, HERE, IDLE, MODES, STEPS, SWITCHES, diagnostic_digest,
               expected, fingerprint, schedule, vectors)


@cache
def reference_hash(name):
    return fingerprint(expected(name))


def check_switch(data):
    require([row["name"] for row in data["log"]] == list(SWITCHES), "project order")
    for row in data["log"]:
        name = row["name"]
        if name == "mismatch":
            want = dict(name=name, code="E_MISMATCH", instance="Capture",
                        primary=dict(file="Capture.xdl", line=17, column=26, end_column=34),
                        event=dict(kind="sample", phase="after", index=2, signal="ready_in",
                                   inputs=vectors("original")[1]["inputs"], expected=0, actual=1),
                        prefix=expected("original")[:1])
        elif name == "missing":
            want = dict(name=name, code="E_NAME", instance="Capture.filter.compare",
                        primary=dict(file=LEAF, line=2, column=27, end_column=34),
                        event=None, prefix=None)
        else:
            want = dict(name=name, samples=len(vectors(name)), trace=reference_hash(name))
        require(row == want, f"stale project or issue at {name}")


def functional(data, index, rounds):
    check_switch(data["switch"])
    sessions = data["sessions"]
    require(sessions.keys() == MODES.keys(), "missing service")
    old = sessions["P"]["events"][0][1]
    new = sessions["P"]["events"][-1][1]
    ids = [s["pid"] for s in sessions.values()] + [old, new, data["switch"]["pid"]]
    require(len(set(ids)) == len(ids) and all(type(n) is int and n > 0 for n in ids), "PID")
    for key, mode in MODES.items():
        session = sessions[key]
        steps = ("open",) * len(INPUTS) + STEPS * (rounds + 1)
        dead = session["failure"]
        if key == "P":
            require(dead == dict(code="E_EDITOR_CHECK", message=dead["message"],
                                 range=span(0, 0, 0), source="xdl-editor", severity=1)
                    and bool(dead["message"]), "missing process failure")
            events = [["+", old]] + [["", old]] * len(steps)
            events.extend([["-", None], ["+", new], ["", new], ["", new]])
        else:
            require(not dead, "unexpected failure")
            events = [[starts(mode, step, i == 0), None] for i, step in enumerate(steps)]
        require(session["mode"] == mode and session["events"] == events and
                session["shutdown"] == ("-" if key == "P" else ""), "compiler lifetime")
        require(session["diagnostics"] == diagnostic_digest(rounds, dead), "LSP replies")

    for key, count in [("samples", rounds), ("wake", 1)]:
        require([(k, s) for k, s, *_ in data[key]] == list(schedule(index, count)), "edit order")
    require([s for s, *_ in data["fault"]] == list(FAILURE), "fault recovery")
    for _, step, first, checked, executed, result in (data["samples"] + data["wake"]
                                                      + [["P", *r] for r in data["fault"]]):
        if step in ("leaf_error", "dead"):
            require(first is not None and executed is None and result is None, "first error")
        else:
            require(first is None and executed is not None and result == reference_hash(step),
                    "unverified replay")
        if rounds == BLOCKS * ROUNDS:
            require(all(type(n) is int and n > 0 for n in (checked, first, executed)
                        if n is not None) and (first <= checked if first else checked < executed),
                    "time order")


def memory(data):
    rows = data["memory"]
    expected_order = [(i * ROUNDS, 0) for i in range(BLOCKS + 1)]
    expected_order.extend((BLOCKS * ROUNDS, n) for n in IDLE)
    require([(r["rounds"], r["idle"]) for r in rows] == expected_order, "memory sequence")
    previous = {}
    last_ns = 0
    for row in rows:
        ns = row["ns"]
        require(type(ns) is int and ns > last_ns and
                (not row["idle"] or ns >= rows[BLOCKS]["ns"] + row["idle"] * 10**9),
                "idle interval")
        last_ns = ns
        require(row["processes"].keys() == MODES.keys(), "missing service memory")
        for k, procs in row["processes"].items():
            session = data["sessions"][k]
            require([p["pid"] for p in procs] == [session["pid"]] +
                    ([session["events"][0][1]] if k == "P" else []), "wrong resident process")
            for p in procs:
                require(all(type(n) is int and n >= 0 for n in p.values()) and p["fds"] and
                        0 < p["Private_Dirty"] + p["Private_Clean"] <= p["Pss"] <= p["Rss"]
                        and p["Swap"] >= 0 and p["ticks"] >= previous.get(p["pid"], 0),
                        "invalid resident counters")
                previous[p["pid"]] = p["ticks"]
    require(data["end"] - data["start"] >= last_ns and data["hz"] > 0, "short window")

    def total(i, k, *fields):
        return sum(p[f] for p in rows[i]["processes"][k] for f in fields)

    result = {}
    for k in MODES:
        private = [total(i, k, "Private_Clean", "Private_Dirty") for i in range(len(rows))]
        fds = [total(i, k, "fds") for i in range(len(rows))]
        idle_ticks = total(-1, k, "ticks") - total(BLOCKS, k, "ticks")
        risks = [key for key, flag in (
            ("private", private[BLOCKS] > 1.10 * private[1]), ("ticks", idle_ticks > 0),
            ("fds", fds[BLOCKS] > fds[1] or fds[-1] > fds[BLOCKS])) if flag]
        result[k] = dict(private_kib=private, pss_kib=[total(i, k, "Pss") for i in range(len(rows))],
                         rss_kib=total(-1, k, "Rss"), swap_kib=total(-1, k, "Swap"),
                         fds=fds, idle_ticks=idle_ticks, risks=risks)
    base = max(result[k]["pss_kib"][-1] for k in "AR")
    final = result["P"]["pss_kib"][-1]
    return dict(services=result, extra_kib=final - base, ratio=final / base,
                child=rows[-1]["processes"]["P"][1], duration_ns=rows[BLOCKS]["ns"],
                idle_ns=rows[-1]["ns"] - rows[BLOCKS]["ns"])


def paired(rows):
    result = {}
    for name, field in (("leaf_error", 2), ("strict", 4), ("restore", 4),
                        ("strict", 3), ("restore", 3)):
        series = {k: [r[field] for r in rows if (r[0], r[1]) == (k, name)] for k in MODES}
        times = {k: [median(ns), sorted(ns)[ceil(.95 * len(ns)) - 1]] for k, ns in series.items()}
        stats = compare(series, "P", times)
        stats["gain"] &= stats["faster"] >= ceil(.8 * len(series["P"]))
        result[name + ("_clear" if field == 3 else "")] = dict(ns=times, **stats)
    return result


def check(data, index):
    require(data["program"] == PROGRAM and data["cpu"] == CPU[index], "binary or CPU")
    require(data["inputs"]["capture"] == tree(WORKSPACE) and
            data["inputs"]["serial"] == tree(HOLDOUT / "project"), "changed project")
    require(0 < data["start"] < data["end"] and len(data["load"]) == 2, "duration")
    functional(data, index, ROUNDS * BLOCKS)
    rows = data["samples"]
    block = ROUNDS * len(MODES) * len(STEPS)
    return dict(cpu=CPU[index], load=data["load"], memory=memory(data), all=paired(rows),
                first=paired(rows[:block]), last=paired(rows[-block:]))


def review(raw):
    one, two = raw
    require(one["end"] < two["start"] and one["inputs"] == two["inputs"] and
            one["hz"] == two["hz"], "overlap or changed inputs")
    windows = [check(data, i) for i, data in enumerate(raw)]
    stops = []
    for group in ("all", "first", "last"):
        for step in STEPS:
            cases = [w[group][step] for w in windows]
            if not all(c["gain"] for c in cases) or all(c["tail_risk"] for c in cases):
                stops.append(f"{group}.{step}")
    risks = {k: sorted(set.intersection(*(set(w["memory"]["services"][k]["risks"])
                                          for w in windows))) for k in MODES}
    return dict(windows=windows, stops=stops, repeated_memory_risk=risks)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", nargs="?", type=Path, default=HERE / "rc2")
    print(json.dumps(review(read(parser.parse_args().directory)), indent=2))
