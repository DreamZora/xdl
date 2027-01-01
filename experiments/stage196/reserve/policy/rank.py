"""Independent, exact 5-by-5 enumeration for the sealed Sedge timing envelope."""
from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
from itertools import product
import json

from .decode import BANKS, LINES, branches, check

FIRST = "strip.near_dot"
SECOND = "strip.far_dot"
REVISION = "xumi-profile-v1"
FRONT = [(k//2, (k+1)//2) for k in range(9)]
BASE = {
    "area-3": (0, 1), "area-2": (1, 0), "area-1": (2, 3),
    "balanced-1": (3, 4), "balanced-2": (4, 3), "balanced-3": (5, 4),
    "timing-1": (6, 5), "timing-2": (7, 6), "timing-3": (8, 7),
}
TIGHT = {**BASE, "area-3": (1, 2), "area-2": (1, 2), "balanced-2": (4, 5), "balanced-3": (5, 6)}


def target(name, kind):
    pin = "CLK" if kind.startswith("pulse") else "D" if name in (FIRST, SECOND) else "I"
    return ("fog", "clk", name, pin, kind, kind != "pulse_low", name != "solid" and kind != "pulse_high")


def scale(key):
    if key[4] == "setup":
        return 2000 if key[2] == "solid" else 4000
    return 20 if key[4] == "hold" else 1000


@dataclass(frozen=True)
class Task:
    budget: int = 100
    capacity: int = 50
    hold: int = 7
    gap: bool = False

    def paths(self, pair):
        i, j = pair
        tip = (630, 290, 186, 116, 100)[i]
        bus = (980, 420, 240, 160, 120)[j]
        late = 2000 - self.budget - tip - bus - 60
        missing = self.gap and i == 4
        # Both sides of the reconvergence matter; the limiting source changes.
        checks = {}
        for src, dst, setup, hold in [
            ("ink", FIRST, 4000+20-120-25-30-20, 80+15+17-30-self.hold),
            (FIRST, SECOND, 4000+24-30-45-50-20, 20+22+28-35-self.hold),
            (SECOND, "echo", 4000-35-45-60-60-90, 24+22+30+25-25),
            (FIRST, "solid", late-30-45-30-45, None if missing else 2000+20+22+20+25+25+35+25-30),
            (SECOND, "solid", late-35-45-20-40, None if missing else 2000+24+22+16+19+25+35+25-30),
        ]:
            checks[src, target(dst, "setup")] = setup
            checks[src, target(dst, "hold")] = hold
        for name, early, latest in [(FIRST, 20, 30), (SECOND, 24, 35)]:
            checks[name, target(name, "pulse_high")] = 2000+early-latest-90
            checks[name, target(name, "pulse_low")] = 2000+early-latest-110
        return checks

    def physical(self):
        points = {}
        for i, j in product(range(5), repeat=2):
            use = (2, 5, 8, 11, 14)[i] + (1, 4, 7, 10, 13)[j]
            if use > self.capacity:
                continue
            paths = self.paths((i, j))
            margins = {}
            for (_, key), value in paths.items():
                if value is not None:
                    margins[key] = min(margins.get(key, value), value)
            t = max(1-Fraction(value, scale(key)) for key, value in margins.items())
            points[i, j] = Point(use, Fraction(use, self.capacity), t, margins, None in paths.values())
        return points

    def hand(self, opt):
        if self.hold == 36 or self.budget == 1571:
            return ()
        if self.budget == 1570:
            return (8,) if self.capacity == 50 else ()
        if self.gap or self.capacity == 26:
            return (7, 6)
        return (TIGHT if self.budget == 220 else BASE)[opt]


@dataclass
class Point:
    used: int
    area: Fraction
    timing: Fraction
    margins: dict
    incomplete: bool

    def valid(self):
        return not self.incomplete and min(self.margins.values()) >= 0

    def dominates(self, other):
        return (self.valid() and self.area <= other.area and self.timing <= other.timing
                and (self.area < other.area or self.timing < other.timing))

    def score(self, opt):
        a, t = self.area, self.timing
        return {
            "area-3": (a, t), "area-2": (4*a+t,), "area-1": (2*a+t,),
            "balanced-1": (a+t,), "balanced-2": (a*a+t*t,), "balanced-3": (max(a, t), a+t),
            "timing-1": (a+2*t,), "timing-2": (a+4*t,), "timing-3": (t, a),
        }[opt]


def rank(task, opt):
    points = task.physical()
    front = [pair for pair, pt in points.items()
             if pt.valid() and not any(q.dominates(pt) for q in points.values())]
    front.sort(key=lambda pair: points[pair].score(opt))
    check(front[:2] == [FRONT[k] for k in task.hand(opt)], ("hand table", task, opt, front))
    return points, front


def pair_of(key):
    _, sites, routes = json.loads(key)
    fixed = {"whistle", "intake", "vent", "bay", "cistern", "well"}
    bank, = set(sites) - fixed
    check(len(sites) == 7 and fixed <= set(sites), ("sites", sites))
    line, = set(LINES).intersection(s for _, edges in routes for s in edges)
    pair = BANKS.index(bank), LINES.index(line)
    nets = Counter(tuple(sorted(edges)) for _, edges in routes if edges)
    check(nets == Counter(tuple(edges) for edges in branches(*pair).values()), (key, "net mismatch"))
    return pair


def numbers(values):
    return {tuple(json.loads(key)): Fraction(value) for key, value in values.items()}


def audit_paths(scenarios, task, cells, pair):
    paths = task.paths(pair)
    check(scenarios["status"] == "met" and list(scenarios["corners"]) == ["fog"], scenarios["status"])
    seen = {}
    for row in scenarios["corners"]["fog"]["checks"]:
        key = target(row["endpoint"], row["check"])
        check(tuple(json.loads(row["target"])) == key and row["clock"] == "clk"
              and not row["missing"] and Fraction(row["reference_ps"]) == scale(key), row)
        src = row["endpoint"] if key[3] == "CLK" else cells[row["path"]["from"]]["name"]
        check((src, key) in paths and Fraction(row["slack_ps"]) == paths[src, key], row)
        check((src, key) not in seen, ("duplicate path", row))
        seen[src, key] = paths[src, key]
    # Same-clock branches can be reduced at the receiver. In that case verify
    # both the earliest and the latest source, not only the endpoint number.
    limiting = {}
    for (src, key), value in paths.items():
        if key not in limiting or value < limiting[key][1]:
            limiting[key] = (src, value)
    for key, (src, value) in limiting.items():
        check(seen.get((src, key)) == value, ("limiting path", key, src, value, seen))
    return {f"{src}->{key[2]}:{key[4]}": value for (src, key), value in paths.items()}


def audit_row(row, point, opt):
    check(row["occupied"] == {"fins": point.used} and row["limiting_pool"] == "fins"
          and Fraction(row["area"]) == point.area == Fraction(row["peak"]), ("resource", row))
    check(numbers(row["slack_ps"]) == point.margins, ("margins", row["slack_ps"], point.margins))
    check(bool(row["rejected"]) != point.valid(), ("eligibility", row))
    if point.incomplete:
        check(any("hold" in reason and "solid" in reason for reason in row["rejected"]), row["rejected"])
    else:
        key = tuple(json.loads(row["limiting_endpoint"]))
        check(Fraction(row["timing"]) == point.timing == 1-Fraction(point.margins[key], scale(key)),
              ("timing", row))
        check(Fraction(row["worst_slack_ps"]) == min(point.margins.values()) and
              Fraction(row["total_negative_slack_ps"]) == sum(min(v, 0) for v in point.margins.values()),
              ("slack summary", row))
    if min(point.margins.values()) < 0:
        check(any("negative slack" in reason for reason in row["rejected"]), row["rejected"])
    expected = list(map(str, point.score(opt))) if point.valid() else None
    check(row["score"] == expected, ("score", row["score"], expected))


def audit(task, opt, info, view, image=None):
    points, front = rank(task, opt)
    check(info["layouts_exhaustive"] is True and view["layouts_exhaustive"] is True,
          "an exhausted, infeasible alternative is not a search cutoff")
    check(info["profile"] == view["profile"] == opt and info["revision"] == REVISION
          and info["available"] == {"fins": task.capacity} and info["timing_applicable"], "policy mismatch")
    refs = {key: scale(key) for _, key in task.paths((0, 0))}
    check(numbers(info["reference_ps"]) == refs, info["reference_ps"])
    seen = {}
    for row in info["candidates"]:
        pair = pair_of(row["key"])
        check(pair in points and pair not in seen, ("invalid or duplicate", pair))
        seen[pair] = row["key"]
        pt = points[pair]
        audit_row(row, pt, opt)
        by = row["dominated_by"]
        check((by is not None) == (pt.valid() and pair not in front), ("dominance", pair, by))
        if by:
            check(points[pair_of(by)].dominates(pt), (pair, by))
    check(set(seen) == set(points), ("omitted alternatives", set(points) - set(seen)))
    rejected = sum(not p.valid() for p in points.values())
    counts = dict(candidates=len(points), frontier=len(front), rejected=rejected,
                  dominated=len(points)-len(front)-rejected)
    check(view["counts"] == counts, (view["counts"], counts))
    for n, label in enumerate(("winner", "runner_up")):
        entry = view[label]
        if n < len(front):
            key = seen[front[n]]
            check(info[label] == key and [entry[k] for k in ("mapping", "sites", "routes")] == json.loads(key)
                  and entry["score"] == list(map(str, points[front[n]].score(opt))), (label, entry, key))
        else:
            check(info[label] is None and entry is None, (label, entry))
    reason = "score" if len(front) > 1 else "only_eligible" if front else None
    check(info["decided_by"] == view["decided_by"] == reason, view["decided_by"])
    if len(front) > 1:
        a, b = (points[pair] for pair in front[:2])
        delta = {k: value-b.margins[k] for k, value in a.margins.items() if value != b.margins[k]}
        for report in (info, view):
            difference = report["winner_minus_runner_up"]
            check(difference["occupied"] == {"fins": a.used-b.used}
                  and numbers(difference["slack_ps"]) == delta, ("delta", difference))
    if front:
        check(tuple(image["pair"]) == front[0] and image["fins"] == points[front[0]].used, "wrong image")
    else:
        witness = min(points, key=lambda pair: (points[pair].timing, seen[pair]))
        check(info["witness"] == seen[witness] and
              Fraction(view["witness"]["worst_slack_ps"]) == min(points[witness].margins.values()),
              ("witness", view["witness"], witness))
    return dict(front=front, counts=counts, decided_by=reason, trials=info["search_trials"],
                exhaustive=info["layouts_exhaustive"], witness=view["witness"])
