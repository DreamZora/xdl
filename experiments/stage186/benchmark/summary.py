"""Summarize complete trials only, independently per part and CPU window."""
from itertools import product
from math import ceil, exp, log, sqrt
from statistics import median

from .cases import LUT, SEEDS, require, workloads

METRICS = ("wall_ns", "cpu_ns", "peak_kib", "read_ns", "graph_ns", "pnr_ns",
           "configure_ns", "encode_ns")
DELIVERY = ("pack_write_ns", "configure_write_ns")
ROUNDS = 9


def stats(values):
    return dict(p50=median(values), p95=sorted(values)[ceil(.95 * len(values)) - 1],
                maximum=max(values))


def interval(savings):
    # Enumerate all 3^9 resamples of paired trials. Each slot keeps its seed,
    # drawing one of the three batches measured for that seed.
    draws = [savings[i::3] for i in range(3)] * 3
    samples = sorted(median(group[k] for group, k in zip(draws, choices))
                     for choices in product(range(3), repeat=ROUNDS))
    return [samples[ceil(q * len(samples)) - 1] for q in (.025, .975)]


def paired(trials, metric):
    arms = {arm: [trial[arm][metric] for trial in trials] for arm in "ARB"}
    a, r, b = arms.values()
    base = [sqrt(x * y) for x, y in zip(a, r)]
    require(min(*base, *b) > 0, f"not measurable: {metric}")
    change = median(z / u for z, u in zip(b, base)) - 1
    noise = exp(median(abs(log(x / y)) for x, y in zip(a, r))) - 1
    ci = interval([1 - z / u for z, u in zip(b, base)])
    arms["baseline"] = base
    measures = {key: stats(value) for key, value in arms.items()}
    threshold = max(.05, noise)
    improved = (-change > threshold and ci[0] > 0
                and measures["B"]["p95"] <= measures["baseline"]["p95"])
    return dict(arms=measures, change=change, noise=noise, saving_ci95=ci,
                improved=improved, regression=change > threshold)


def summarize(rows, parts, screen_only):
    index = {}
    # Old records contain neither delivery span. Do not invent one by
    # adding the in-memory phases, or mix the two probe versions.
    delivery = None
    for row in rows:
        if delivery is None:
            delivery = DELIVERY if any(key in row for key in DELIVERY) else ()
        require(tuple(key for key in DELIVERY if key in row) == delivery,
                "incomplete or mixed image-delivery samples")
        key = (row["part"], row["workload"], row["window"], row["round"])
        trial = index.setdefault(key, {})
        arm = row["arm"]
        require(arm not in trial and row["seed"] == SEEDS[(row["round"] - 1) % 3], (key, arm))
        trial[arm] = row
    require(all(set(t) == set("ARB") for t in index.values()), "incomplete trial")

    screen = {}
    cases = 0
    for part in parts:
        windows = []
        for window in range(2):
            trials = [index.pop((part, LUT, window, i + 1)) for i in range(ROUNDS)]
            metrics = {key: paired(trials, key) for key in METRICS + delivery}
            for key in ("index_ns", "indexed_route_ns"):
                metrics[key] = dict(arms={"B": stats([t["B"][key] for t in trials])})
            windows.append(metrics)
            for key in ("configure_ns", *delivery, "wall_ns", "peak_kib"):
                m = metrics[key]
                print(part, "window", window, key, round(m["arms"]["baseline"]["p50"]),
                      "->", round(m["arms"]["B"]["p50"]),
                      f"change {m['change']:+.1%}, noise {m['noise']:.1%}")
        screen[part] = dict(windows=windows,
                            configure_improved=all(w["configure_ns"]["improved"] for w in windows),
                            investigate=[k for k in ("wall_ns", "peak_kib")
                                         if all(w[k]["regression"] for w in windows)])
        if not screen_only:
            for name in workloads(part):
                if name != LUT:
                    for i in range(1, len(SEEDS) + 1):
                        index.pop((part, name, 0, i))
                        cases += 1
    require(not index, "unexpected trial")
    return dict(screen=screen, coverage_cases=cases, samples=len(rows), screen_only=screen_only)
