"""Recompute the first eligible pair and both primary and supplementary decisions."""
import argparse
import json
from itertools import combinations
from math import exp, log, sqrt
from pathlib import Path
from statistics import median
from unittest.mock import patch

from ...stage74.report import require
from ...stage79a import ORDERS
from ...stage82delivery import read
from ...stage83perf.report import environment
from ...stage88release import groups, review as original
from ...stage88release.prepare import save
from ...stage88repeat.review import decide
from . import HERE, peak_archive

BLOCKS = {"map": 5, "netmap": 1}
KEYS = {mode: {k: v for k, v in original.KEYS.items() if v == mode} for mode in BLOCKS}


def primary(row):
    return dict(row, runs={k: rows[:6] for k, rows in row["runs"].items()})


def matrix(rows, phases, field):
    return [[sum(r["values"][k][p][field] for p in phases) for k in "ABR"] for r in rows]


def assess(row, mode, index):
    """Use the same strict wait line over the first six rounds and over the full window."""
    with patch.object(original, "KEYS", KEYS[mode]):
        commands = list(original.commands(row["runs"], ORDERS[:6] * BLOCKS[mode]))
    for v in commands:
        require(v["private_core"] is True and v["affinity"] == [row["cpu"]] and v["cpu"] == row["cpu"]
                and all(type(v[k]) is int for k in ("wait", "wall", "cpu_ns"))
                and 0 <= v["wait"] <= v["wall"] and min(v["wall"], v["cpu_ns"]) > 0, "invalid sample")
    waits = []
    for rows in row["runs"].values():
        blocks = [rows[i:i+6] for i in range(0, len(rows), 6)]
        require(all(a != b for a, b in combinations(blocks, 2)), "repeated six-round block")
        for phases in groups(mode).values():
            totals = matrix(rows, phases, "wall")
            queued = matrix(rows, phases, "wait")
            for n in {6, len(rows)}:
                waits.extend(sum(q)/sum(t) for q, t in zip(zip(*queued[:n]), zip(*totals[:n])))
    return environment(row, index, sum(v["wall"] for v in commands), max(waits))


def thirty(values):
    require(len(values) == 30, "missing supplemental rounds")
    ratios = [b / sqrt(a*r) for a, b, r in values]
    noise = exp(median(abs(log(a/r)) for a, _, r in values))
    p = {k: [median(v), sorted(v)[28]] for k, v in zip("ABR", zip(*values))}
    ordered = sorted(ratios)
    low, high = ordered[9], ordered[20]
    band = "below" if high < 1.05 else "above" if low > 1.05 else "touch_or_cross"
    return dict(ratio=median(ratios), noise=noise, p50_p95=p,
                rank_10_21=[low, high], band_vs_105=band,
                low=sum(t <= .95 for t in ratios), high=sum(t >= 1.05 for t in ratios),
                risk=noise > 1.10 or median(ratios) > max(1.05, noise),
                tail=p["B"][1] > max(p["A"][1], p["R"][1]) * max(1.10, noise))


def direction(observations):
    """Keep the original equivalence decision separate from a consistent change in speed."""
    require(len(observations) == 4, "expected two metrics in two windows")
    if all(m["faster"] for m, _ in observations):
        return "faster"
    if all(m["equivalent"] for m, _ in observations):
        return "equivalent"
    if all(m["noise"] <= 1.10 and m["ratio"] > max(1.05, m["noise"])
           and min(m["references"]) > 1 and sum(b > max(a, r) for a, b, r in values) >= 5
           for m, values in observations):
        return "slower"
    return "uncertain"


def summarize(pair, mode, rss):
    env = [assess(row, mode, i) for i, row in enumerate(pair)]
    subset = dict(rss, runs={k: rss["runs"][k] for k in KEYS[mode]})
    with patch.object(original, "KEYS", KEYS[mode]):
        result = original.summarize(list(map(primary, pair)), subset, rss["controls"])
    stops, extra, directions = {}, {}, {}
    for key, tests in result["decisions"].items():
        for name, item in tests.items():
            reasons = item["stop"].copy()
            label = f"{key}/{name}"
            phases = groups(mode)[name]
            directions[label] = direction([
                (w["results"][key][name][field], matrix(r["runs"][key][:6], phases, field))
                for w, r in zip(result["windows"], pair) for field in original.METRICS
            ])
            if mode == "map":
                extra[label] = {}
                for field in original.METRICS:
                    both = [thirty(matrix(r["runs"][key], phases, field)) for r in pair]
                    extra[label][field] = both
                    if any(v["risk"] for v in both):
                        reasons.append(field + " supplemental risk")
                    if all(v["tail"] for v in both):
                        reasons.append(field + " supplemental tail")
            if reasons:
                stops[label] = reasons
    return dict(quiet=all(w["quiet"] for w in env), environment=env, original=result,
                supplemental=extra, stops=stops, directions=directions)


def review(root):
    old, _, historical = peak_archive(HERE / "results", production=False)
    stamp, rss, memory = peak_archive(root)
    require(old["programs"]["B"] != stamp["programs"]["B"], "mixed development versions")
    series = root / "series"
    result = dict(**stamp, memory_stops=memory["stops"], paths={},
                  historical=dict(**old, memory_stops=historical["stops"]))
    seen = []
    for mode in BLOCKS:
        folder = series / mode
        files = sorted(p.name for p in folder.iterdir())
        require(files and len(files)%2 == 0, "incomplete pairs")
        observations = []
        for i in range(0, len(files), 2):
            group = i//2 + 1
            require(files[i:i+2] == [f"{group}-{j}.json.gz" for j in (1, 2)], "missing window")
            pair = [read(folder / v) for v in files[i:i+2]]
            for row in pair:
                require(row["group"] == group and all(row[k] == v for k, v in stamp.items()),
                        "program or peak mismatch")
                require(all(w["preflight"] != row["preflight"] and w["runs"] != row["runs"]
                            for w in seen), "duplicate window")
                seen.append(row)
            observations.append(summarize(pair, mode, rss))
        selected = decide(observations)
        result["paths"][mode] = dict(groups=observations, selected=selected,
                                     passed=selected is not None and not observations[selected-1]["stops"])
    return result


def inspect(root, *, write=False):
    report = review(root)
    target = root / "summary.json.gz"
    if write:
        save(target, report)
    require(read(target) == report, "stale summary")
    return dict(memory=report["memory_stops"], **{
        mode: dict(selected=v["selected"], passed=v["passed"], stops=[g["stops"] for g in v["groups"]],
                   directions=v["groups"][v["selected"]-1]["directions"] if v["selected"] else None)
        for mode, v in report["paths"].items()})


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("work", type=Path, default=HERE / "production", nargs="?")
    cli.add_argument("--save", action="store_true")
    args = cli.parse_args()
    print(json.dumps(inspect(args.work, write=args.save), indent=2))
