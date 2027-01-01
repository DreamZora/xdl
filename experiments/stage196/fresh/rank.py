"""Juniper: enumerate the two output drivers from the independent hand tables."""
from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
from itertools import product
import json

from .decode import check

# Nz only: fingers, warm (early, late), cold (early, late).
DRIVE = {
    "S0": (4, (255, 1810), (174, 1448)), "C0": (4, (237, 1490), (143, 1192)),
    "S1": (6, (210, 1220), (132, 976)), "C1": (7, (183, 1090), (117, 872)),
    "S2": (9, (175, 960), (108, 768)), "C2": (13, (130, 780), (84, 624)),
    "S3": (18, (114, 560), (80, 448)), "C3": (24, (107, 480), (72, 384)),
    "S4": (26, (92, 440), (66, 352)), "C4": (33, (79, 410), (55, 328)),
}
# Input pad + branch + gate + output pad (ps), excluding Nz.
REST = {"warm": {"x": (69, 130), "y": (67, 106)}, "cold": {"x": (40, 85), "y": (35, 79)}}
PADS = {"padD", "padB", "padA", "padE", "padC"}
OUTPUTS = ("ones", "twos")
FRONT = [("S"+str((i+1)//2), "C"+str(i//2)) for i in range(9)]
# Sealed winner and runner-up, by hand-table row, at 2000 and 1580 ps.
ANSWERS = {
    "area-1": ((2, 3), (2, 3)), "area-2": ((1, 0), (2, 3)), "area-3": ((0, 1), (2, 3)),
    "balanced-1": ((3, 2), (3, 4)), "balanced-2": ((4, 3), (5, 4)), "balanced-3": ((5, 4), (5, 6)),
    "timing-1": ((6, 7), (6, 7)), "timing-2": ((7, 6), (7, 8)), "timing-3": ((8, 7), (8, 7)),
}


def endpoint(corner, out, kind):
    return (corner, "clk", out, "I", kind, True, True)


@dataclass(frozen=True)
class Task:
    period: int = 2000
    variant: str = "base"

    @property
    def available(self):
        return 60 if self.variant == "cap" else 64

    def scale(self, kind):
        return self.period if kind == "setup" else 10

    def paths(self, pair):
        result = {}
        for out, gate in zip(OUTPUTS, pair, strict=True):
            for corner, wires in REST.items():
                missing = corner == "cold" and (self.variant == "absent" or
                                                (self.variant == "gap" and gate == "C4"))
                early, late = DRIVE[gate][1 if corner == "warm" else 2]
                budget = -102 if self.variant == "hold" and out == "ones" else 0
                for src, (lo, hi) in wires.items():
                    result[corner, src, out, "setup"] = None if missing else self.period - late - hi
                    result[corner, src, out, "hold"] = None if missing else early + lo + budget
        return result

    def physical(self):
        points = {}
        for s, c in product(range(5), repeat=2):
            pair = ("S"+str(s), "C"+str(c))
            used = sum(DRIVE[g][0]+1 for g in pair)
            if used > self.available or (self.variant == "wrong" and s == 4):
                continue
            paths = self.paths(pair)
            margin = {}
            for (corner, _, out, kind), slack in paths.items():
                if slack is not None:
                    key = endpoint(corner, out, kind)
                    margin[key] = min(slack, margin.get(key, slack))
            t = max(max(0, 1 - Fraction(value, self.scale(key[4]))) for key, value in margin.items())
            points[pair] = Point(used, Fraction(used, self.available), t, margin, None in paths.values())
        return points

    def indices(self, opt):
        if self.period == 569 or self.variant == "absent":
            return ()
        if self.period == 570:
            return () if self.variant == "cap" else (8,)
        if self.variant in ("wrong", "hold"):
            return (6, 5)
        if self.variant in ("gap", "cap"):
            return (7, 6)
        return ANSWERS[opt][self.period == 1580]


@dataclass
class Point:
    used: int
    area: Fraction
    timing: Fraction
    margin: dict
    missing: bool

    @property
    def eligible(self):
        return not self.missing and min(self.margin.values()) >= 0

    def dominates(self, other):
        return (self.eligible and self.area <= other.area and self.timing <= other.timing
                and (self.area, self.timing) != (other.area, other.timing))

    def score(self, opt):
        a, t = self.area, self.timing
        return {
            "area-1": (2*a+t,), "area-2": (4*a+t,), "area-3": (a, t),
            "balanced-1": (a+t,), "balanced-2": (a*a+t*t,), "balanced-3": (max(a, t), a+t),
            "timing-1": (a+2*t,), "timing-2": (a+4*t,), "timing-3": (t, a),
        }[opt]


def physical_key(text):
    _, sites, routes = json.loads(text)
    pair = tuple(sorted(set(sites) - PADS, reverse=True))
    check(len(pair) == 2 and len(sites) == 7 and PADS <= set(sites), sites)
    s, c = pair
    check(s.startswith("S") and c.startswith("C"), pair)
    actual = Counter(tuple(sorted(edges)) for _, edges in routes if edges)
    expected = Counter([(c+"x", s+"x"), (c+"y", s+"y"), (c+"z",), (s+"z",)])
    check(actual == expected, (pair, "net branches", actual, expected))
    return pair


def margins(data):
    return {tuple(json.loads(key)): Fraction(value) for key, value in data.items()}


def audit_row(row, point, task, opt):
    check(row["occupied"] == {"fingers": point.used} and row["limiting_pool"] == "fingers"
          and Fraction(row["area"]) == Fraction(row["peak"]) == point.area, ("usage", row))
    check(margins(row["slack_ps"]) == point.margin, ("endpoint mismatch", row, point.margin))
    check(bool(row["rejected"]) != point.eligible, ("eligibility", row))
    if point.missing:
        check(any("cold" in reason for reason in row["rejected"]), ("missing corner", row))
    else:
        tight = tuple(json.loads(row["limiting_endpoint"]))
        scale = task.scale(tight[4])
        check(Fraction(row["timing"]) == point.timing == 1 - Fraction(point.margin[tight], scale),
              ("limiting endpoint", row))
        check(Fraction(row["worst_slack_ps"]) == min(point.margin.values()) and
              Fraction(row["total_negative_slack_ps"]) == sum(min(ps, 0) for ps in point.margin.values()),
              ("WNS/TNS", row))
    if min(point.margin.values()) < 0:
        check(any("negative slack" in reason for reason in row["rejected"]), ("negative slack", row))
    expected = list(map(str, point.score(opt))) if point.eligible else None
    check(row["score"] == expected, ("score", row, expected))


def check_paths(task, pair, report, cells):
    scenarios = report["timing_analysis"]["scenarios"]
    check(scenarios["status"] == "met", scenarios["status"])
    measured = {}
    for corner, data in scenarios["corners"].items():
        for row in data["checks"]:
            path = row["path"]
            src, out = (cells[path[key]]["name"] for key in ("from", "to"))
            kind = row["check"]
            key = corner, src, out, kind
            check(not row["missing"] and key not in measured and row["endpoint"] == out
                  and row["clock"] == "clk" and row["launch_rising"] and row["capture_rising"]
                  and tuple(json.loads(row["target"])) == endpoint(corner, out, kind)
                  and Fraction(row["reference_ps"]) == task.scale(kind), row)
            measured[key] = Fraction(row["slack_ps"])
    check(measured == task.paths(pair), ("path mismatch", measured, task.paths(pair)))
    return {" ".join(k): str(ps) for k, ps in measured.items()}


def audit_selection(task, opt, info, view, decoded=None):
    """Compute expected choices using only the task, then compare each recorded proposal."""
    points = task.physical()
    front = [pair for pair, p in points.items() if p.eligible and
             not any(q.dominates(p) for q in points.values())]
    front.sort(key=lambda pair: points[pair].score(opt))
    check(front[:2] == [FRONT[i] for i in task.indices(opt)], ("hand ranking", task, opt, front))
    check(info["revision"] == "xumi-profile-v1" and info["profile"] == view["profile"] == opt
          and info["available"] == {"fingers": task.available} and type(info["layouts_exhaustive"]) is bool
          and info["timing_applicable"], (task, opt, "profile, coverage or budget"))
    references = {endpoint(a, b, c): task.scale(c)
                  for a, b, c in product(REST, OUTPUTS, ("setup", "hold"))}
    check(margins(info["reference_ps"]) == references, info["reference_ps"])
    seen = set()
    for row in info["candidates"]:
        pair = physical_key(row["key"])
        check(pair in points and pair not in seen, ("illegal or duplicate", pair))
        seen.add(pair)
        point = points[pair]
        audit_row(row, point, task, opt)
        by = row["dominated_by"]
        if by is not None:
            check(point.eligible and points[physical_key(by)].dominates(point), (pair, by))
        else:
            check(point.eligible == (pair in front), (pair, by))
    check(seen == set(points), ("missing placements", set(points) - seen))
    rejected = sum(not p.eligible for p in points.values())
    check(view["counts"] == dict(candidates=len(points), frontier=len(front), rejected=rejected,
                                dominated=len(points)-rejected-len(front)), view["counts"])
    for i, field in enumerate(("winner", "runner_up")):
        entry = view[field]
        if i >= len(front):
            check(info[field] is None and entry is None, field)
        else:
            check(physical_key(info[field]) == front[i] and
                  [entry[k] for k in ("mapping", "sites", "routes")] == json.loads(info[field])
                  and entry["score"] == list(map(str, points[front[i]].score(opt))), (field, entry))
    reason = "score" if len(front) > 1 else "only_eligible" if front else None
    check(view["decided_by"] == info["decided_by"] == reason, view["decided_by"])
    if len(front) > 1:
        a, b = (points[k] for k in front[:2])
        delta = view["winner_minus_runner_up"]
        diff = {k: ps-b.margin[k] for k, ps in a.margin.items() if ps != b.margin[k]}
        check(delta["occupied"] == {"fingers": a.used-b.used}
              and margins(delta["slack_ps"]) == diff, ("selection difference", delta))
    if front:
        check(tuple(decoded["gates"]) == front[0], ("selected gates", decoded, front))
    elif task.variant == "absent":
        check(view["witness"] is None, "incomplete corner became a witness")
    else:
        witness = FRONT[8] if task.period == 569 else FRONT[7]
        check(physical_key(info["witness"]) == witness and
              Fraction(view["witness"]["worst_slack_ps"]) == min(points[witness].margin.values()),
              view["witness"])
    return dict(frontier=front, counts=view["counts"], decided_by=reason,
                search_trials=view["search_trials"], layouts_exhaustive=info["layouts_exhaustive"], witness=view["witness"])
