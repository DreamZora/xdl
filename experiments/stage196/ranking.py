"""Independently audit all four P1 routes, including discarded and tied mappings."""
from collections import Counter
from fractions import Fraction
from itertools import product
import json

from experiments.stage175.native.verify import require
from .relay.oracle import DELAY, rank

REGISTERS = ("n", "f", "z", "t", "p", "open_q", "tone_q")
OUTPUTS = ("shutter", "chirp")
ROUTES = set(product((0, 1), repeat=2))


def endpoints(period, paths):
    """Worst endpoint margins for the physical pair, in ps, before looking at a report."""
    margins = {}
    for i, name in enumerate(REGISTERS):
        margins[name, "setup"] = period - (40 if i < 5 else paths[i-5])
        # Every D also has the reset branch. Its margin (10+10-2) is
        # smaller than the 48 ps control path or either long path's hold.
        margins[name, "hold"] = 18
        for check in ("pulse_low", "pulse_high"):
            margins[name, check] = period // 2 - 20
    for name in OUTPUTS:
        margins[name, "setup"] = period - 40
        margins[name, "hold"] = 18
    return margins


def key(endpoint, kind):
    clock = kind.startswith("pulse")
    pin = "CLK" if clock else "I" if endpoint in OUTPUTS else "D"
    return ("single", "clk", endpoint, pin, kind, kind != "pulse_low", kind != "pulse_high")


def check_timing(scenarios, period, decoded):
    """Check both reset and data arrivals, not just their reduction for ranking."""
    require(scenarios["status"] == "met", scenarios["status"])
    expected = Counter()
    for (endpoint, kind), slack in endpoints(period, decoded["paths_ps"]).items():
        target = key(endpoint, kind)
        expected[target, slack] += 1
        if endpoint in REGISTERS and kind in ("setup", "hold"):
            # Inputs have their data and reset branches; the last pair have
            # a same-clock cone and the reset branch. Early propagation keeps
            # the shortest branch of the cone (control), not its longest.
            if kind == "setup":
                expected[target, period-40] += 1
            else:
                expected[target, 48 if endpoint in REGISTERS[-2:] else 18] += 1
    actual = Counter()
    for row in scenarios["corners"]["single"]["checks"]:
        target = tuple(json.loads(row["target"]))
        require(not row["missing"] and row["clock"] == "clk" and
                target == key(row["endpoint"], row["check"]), row)
        scale = period if row["check"] == "setup" else 2
        require(Fraction(row["reference_ps"]) == scale, row)
        actual[target, Fraction(row["slack_ps"])] += 1
    require(actual == expected, ("missing paths", expected - actual, "extra paths", actual - expected))


def route(row):
    """Recover the pair from actual switches, independently of estimated costs."""
    _, sites, routes = json.loads(row["key"])
    edges = [edge for _, hops in routes for edge in hops]
    west, east = int("cw" in edges), int("ie" in edges)
    wanted = ["s0", "s1", "s2", "s3", "s4", "cw" if west else "mw", "ie" if east else "me"]
    require(sorted(edges) == sorted(wanted), (edges, wanted))
    slots = {"silver", "kite", "cinder" if west else "mica", "ivy" if east else "mica"}
    require(set(sites) & {"mica", "cinder", "ivy", "silver", "kite"} == slots, sites)
    require(row["occupied"] == {"positions": len(slots)}, (sites, row["occupied"]))
    return west, east


def check_row(row, profile, grade, period, gap):
    w, e = route(row)
    paths = DELAY[grade][w], DELAY[grade][e]
    area = Fraction(3 + int(w or e), 5)
    timing = Fraction(max(paths), period)
    missing = gap == 2 or (gap == 1 and e)
    require(Fraction(row["area"]) == area and row["limiting_pool"] == "positions", row["area"])
    margins = endpoints(period, paths)
    expected = {key(*k): ps for k, ps in margins.items()}
    actual = {tuple(json.loads(k)): Fraction(v) for k, v in row["slack_ps"].items()}
    require(actual == expected, ((w, e), "wrong margins", actual, expected))
    require(Fraction(row["timing"]) == timing and
            Fraction(row["worst_slack_ps"]) == min(margins.values()), (w, e, row["timing"]))
    require(tuple(json.loads(row["limiting_endpoint"])) in
            {key(name, "setup") for name, delay in zip(REGISTERS[-2:], paths)
             if delay == max(paths)}, row["limiting_endpoint"])
    if missing:
        # The arm still has a known shortest control path. That does not
        # repair a missing minimum on a different, reconverging path.
        require(any("tone_q" in reason and "hold" in reason and "(min)" in reason
                    for reason in row["rejected"]), row["rejected"])
    if max(paths) > period:
        require(any("negative slack" in reason for reason in row["rejected"]), row["rejected"])
    invalid = missing or max(paths) > period
    require(bool(row["rejected"]) == invalid, (w, e, row["rejected"]))
    if invalid:
        require(row["score"] is None and row["dominated_by"] is None, row["score"])
        return (w, e), None
    score = rank(profile, area, timing)
    score = score if isinstance(score, tuple) else (score,)
    require(tuple(map(Fraction, row["score"])) == score, (w, e, row["score"], score))
    # One pool, no channels: the fallback peak is the same exact fraction.
    require(Fraction(row["peak"]) == area, row["peak"])
    return (w, e), (score, max(area, timing), area + timing, area, row["key"])


def check_ranking(info, selection, profile, grade, period, gap, decoded=None):
    require((info["profile"], info["revision"], info["available"]) ==
            (profile, "xumi-profile-v1", {"positions": 5}), "wrong policy or pool")
    trials = info["search_trials"]
    require(all(type(trials[k]) is int and trials[k] > 0 for k in ("site", "edge")), trials)
    rows = {row["key"]: row for row in info["candidates"]}
    checked = {k: check_row(row, profile, grade, period, gap) for k, row in rows.items()}
    seen = {pair for pair, _ in checked.values()}
    require(seen == ROUTES, ("missing physical combinations", ROUTES - seen))
    frontier = []
    for k, (pair, order) in checked.items():
        if order is None:
            continue
        by = rows[k]["dominated_by"]
        if pair[0] != pair[1]:
            require(by in checked and checked[by][1] and checked[by][0] in ((0, 0), (1, 1)),
                    (pair, "mixed route is dominated", by))
        else:
            require(by is None, (pair, "wrongly dominated", by))
            frontier.append(order)
    frontier.sort()
    counts = selection["counts"]
    n_rejected = sum(order is None for _, order in checked.values())
    require(counts == dict(candidates=len(rows), rejected=n_rejected, frontier=len(frontier),
                           dominated=len(rows)-n_rejected-len(frontier)), counts)
    for i, field in enumerate(("winner", "runner_up")):
        candidate = frontier[i][-1] if i < len(frontier) else None
        require(info[field] == candidate, (field, info[field], candidate))
        entry = selection[field]
        if candidate is None:
            require(entry is None, field)
        else:
            require([entry["mapping"], entry["sites"], entry["routes"]] == json.loads(candidate)
                    and entry["score"] == rows[candidate]["score"], (field, entry))
    if not frontier:
        require(decoded is None, "image from a rejected set")
        if gap:
            require(selection["witness"] is None, "missing early bound used as a witness")
        else:
            require(checked[info["witness"]][0] == (1, 1) and
                    selection["witness"]["worst_slack_ps"] == "-30", selection["witness"])
        reason = None
    else:
        require(tuple(decoded["select"]) == checked[info["winner"]][0], "winner and image disagree")
        if len(frontier) > 1:
            reason = next(label for label, a, b in zip(("score", "max", "sum", "peak", "key"),
                                                       frontier[0], frontier[1]) if a != b)
            first, second = (rows[info[k]] for k in ("winner", "runner_up"))
            difference = first["occupied"]["positions"] - second["occupied"]["positions"]
            delta = {"positions": difference} if difference else {}
            require(selection["winner_minus_runner_up"]["occupied"] == delta, "resource difference")
        else:
            reason = "dominance" if counts["dominated"] else "only_eligible"
    require(info["decided_by"] == selection["decided_by"] == reason, selection["decided_by"])
    return dict(search_trials=trials, counts=counts, decided_by=reason,
                combinations=sorted(seen), layouts_exhaustive=info["layouts_exhaustive"])
