"""Join complete scenario tables. Compare native views with isolated processes."""
from collections import Counter
import csv
from pathlib import Path

from ...stage10 import CHECKS
from . import CONTROL, CORNERS, FAST, LIMITS, MODES, SLOW, envelope, inventory, require
from .measure import Point

DELTA = 3  # fs at six fractional digits in ns


def clean(tables):
    expected = {(mode, c, *key) for mode in LIMITS for c in CORNERS for key in CHECKS}
    require(expected == tables.keys(), "wrong control or matrix coverage")
    for (_, corner, *_), value in tables.items():
        require(corner == value.corner, "wrong reported corner")
    for c in CORNERS:
        for key in CHECKS:
            base = tables[(CONTROL, c, *key)]
            require(base.slack > 0, "control violation")
            for mode in MODES:
                actual = tables[(mode, c, *key)]
                shift = 0
                if mode == "speed" and key[2] == "max":
                    shift = -9_000_000
                if mode == "peripheral" and key[2] == "min" and key[1].startswith("sum["):
                    shift = -150_000
                direction = 1 if key[2] == "max" else -1
                require(abs(actual.arrival - base.arrival) <= DELTA
                        and abs(actual.required - base.required - direction*shift) <= DELTA
                        and abs(actual.slack - base.slack - shift) <= DELTA,
                        f"unexpected timing shift {(mode, c, key)}")
    grid = inventory((k, p) for k, p in tables.items() if k[0] != CONTROL)
    violations = [k for k, p in grid.items() if p.slack < 0]
    require(Counter((m, c, kind) for m, c, _, _, kind in violations) ==
            Counter({("speed", SLOW, "max"): 16, ("peripheral", FAST, "min"): 5}),
            "wrong violating views")
    for mode, _, launch, end, _ in violations:
        if mode == "speed":
            require(launch.startswith(("left[", "right[")) and end.startswith("total["),
                    "unexpected setup violation")
        else:
            require(launch.startswith("total[") and end.startswith("sum["), "unexpected hold violation")
    return grid


def summarize(points):
    groups = {}
    for kind in ("min", "max"):
        table = {k: p.slack for k, p in points.items() if k[-1] == kind}
        worst = min(table.values())
        groups[kind] = dict(slack_fs=worst, violations=sum(v < 0 for v in table.values()),
                            ties=sorted(k for k, v in table.items() if v == worst))
    return dict(observed=len(points), **groups)


def native(mode, tables, views):
    """The no-selector query checks the envelope only, never coverage."""
    selection = Counter()
    require(set(views) == {*CORNERS, "worst"}, "missing native corner")
    for corner in CORNERS:
        for key in CHECKS:
            require(views[corner].get(key) == tables[(mode, corner, *key)],
                    f"native/single disagreement: {mode} {corner} {key}")
    for key in CHECKS:
        worst = views["worst"].get(key)
        values = [views[c][key] for c in CORNERS]
        require(worst in values and worst.slack == min(p.slack for p in values),
                f"incorrect no-selector query: {mode} {key}")
        selection[worst.corner] += 1
    return dict(selection)


def save(folder, tables):
    header = ("mode", "corner", "launch", "capture", "check", "arrival_fs", "required_fs", "slack_fs")
    with (folder / "views.tsv").open("w") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(header)
        for key in sorted(tables):
            writer.writerow([*key, *tables[key][:3]])
    grid = clean(tables)
    with (folder / "worst.tsv").open("w") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(["launch", "capture", "check", "slack_fs", "all_worst_views"])
        for key, (slack, tied) in envelope(grid).items():
            writer.writerow([*key, slack, " ".join(f"{m}/{c}" for m, c in tied)])


def load(folder):
    with (Path(folder) / "views.tsv").open() as stream:
        rows = csv.reader(stream, delimiter="\t")
        require(next(rows) == ["mode", "corner", "launch", "capture", "check", "arrival_fs",
                               "required_fs", "slack_fs"], "incorrect matrix header")
        points = {}
        for mode, c, a, b, kind, arrival, required, slack in rows:
            key = mode, c, a, b, kind
            require(key not in points, "duplicate scene/path/check")
            p = Point(int(arrival), int(required), int(slack), c)
            delta = p.arrival-p.required if kind == "min" else p.required-p.arrival
            require(abs(delta-p.slack) <= 2, "invalid stored observation")
            points[key] = p
    clean(points)
    return points
