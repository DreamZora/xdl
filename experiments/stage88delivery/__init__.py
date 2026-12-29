"""Bounded waiting before the first timed command of each 88d window."""
from pathlib import Path

from ..stage74 import digest
from ..stage74.report import require
from ..stage78perf import choose
from ..stage82cpu import CORES
from ..stage82delivery import read
from ..stage88release import STATIC, TRIAL

HERE = Path(__file__).resolve().parent
GENERATION = HERE.parent / "stage88generate/results"
LIMIT = 4


def screen(env, index):
    choose(env)  # also validates tick counts, topology, duration and survey sizes
    require(all(group in env["groups"] for group in CORES), "CPU topology changed")
    samples = [s for w in env["windows"] for s in w["samples"]]
    require(all(s["load1"] >= 0 and s["unreadable"] == 0 for s in samples), "incomplete survey")
    tools = sorted({name for s in samples for name in s["processes"]})
    peak = max(s["load1"] for s in samples)
    ticks = [w["ticks"][str(cpu)] for w in env["windows"] for cpu in CORES[index]]
    idle = all(10 * t["idle"] > 9 * t["total"] for t in ticks)
    return dict(ready=not tools and peak < 8 and idle, tools=tools, peak_load=peak,
                max_busy=max(1 - t["idle"] / t["total"] for t in ticks))


def selection(probes, index):
    require(0 < len(probes) <= LIMIT, "invalid number of preflights")
    results = [screen(probe, index) for probe in probes]
    require(not any(r["ready"] for r in results[:-1]), "continued after first quiet preflight")
    require(results[-1]["ready"] or len(probes) == LIMIT, "started early under load")
    return results


def inputs(root, original):
    from ..stage88generate.review import peaks, validate

    controls = root / "controls.json.gz"
    rss = root / "series/rss.json.gz"
    data = read(controls)
    validate(data)
    builds = data["build"]["programs"]
    require(builds["A"] == STATIC and builds["B"] not in (STATIC, TRIAL), "wrong comparison")
    require(data["systems"] == original["systems"], "changed commands, files or replies")
    stamp = dict(controls=digest(controls), programs=builds, peak=digest(rss))
    independent = peaks(read(rss), stamp["controls"])
    return data, stamp, independent["stops"]
