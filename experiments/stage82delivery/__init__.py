"""Independent confirmation of the original pair of statically linked releases."""
import gzip
import json
from math import sqrt
from pathlib import Path

from ..stage74.report import require
from ..stage79a import PHASES, issues, summarize

HERE = Path(__file__).resolve().parent
LIMIT = 4


def read(path):
    raw = path.read_bytes()
    return json.loads(gzip.decompress(raw) if path.suffix == ".gz" else raw)


def reference():
    original = read(HERE.parent/"stage79a/1.json.gz")
    return {k: original[k] for k in ("cases", "binaries")}


def interval(ratios):
    require(len(ratios) == 12 and min(ratios) > 0, "incomplete ratio set")
    values = sorted(ratios)
    return [values[2], values[9]]


def table(row):
    require(all(row[key] == ref for key, ref in reference().items()), "changed release or workload")
    data = summarize(row)
    if data:
        minimum = sum(phase["wall"] for items in row["runs"].values() for run in items
                      for phases in run["values"].values() for phase in phases.values())
        require(0 <= row["samples"][0]["seconds"] < 1.5
                and row["samples"][-1]["seconds"] * 1e9 >= minimum, "truncated load survey")
    output = {}
    for name, stats in data.items():
        times = stats["total"]
        triples = [[sum(s["wall"] for s in r["values"][k].values()) for k in "ABR"]
                   for r in row["runs"][name]]
        low, high = interval([b / sqrt(a*r) for a, b, r in triples])
        a, b, r = (times["p50_p95"][k][1] for k in "ABR")
        output[name] = dict(total=times, cpu=stats["cpu_ns"], bounds=[low, high],
                            within=not issues(row) and .95 < low and high < 1.05 and times["noise"] <= 1.10,
                            tail=b > max(a, r)*max(1.10, times["noise"]))
    return dict(excluded=issues(row), cpu=row.get("cpu"), observations=output)


def decide(groups, *, limit=LIMIT):
    require(0 < len(groups) <= limit, "missing or extra group")
    history = []
    seen = set()
    for pair in groups:
        require(len(pair) == 2, "incomplete pair")
        for w in pair:
            stamp = json.dumps(w["preflight"], sort_keys=True)
            require(stamp not in seen, "duplicate preflight")
            seen.add(stamp)
        windows = [table(w) for w in pair]
        history.append(windows)
        if any(w["excluded"] for w in windows):
            continue
        require(len(history) == len(groups), "continued after a valid pair")
        require(pair[0]["policy"] == pair[1]["policy"], "different frequency policy")
        result = {}
        for name in PHASES:
            x, y = (w["observations"][name] for w in windows)
            d = x["total"]["direction"]
            direction = d if d == y["total"]["direction"] else "uncertain"
            result[name] = dict(direction=direction, equivalent=x["within"] and y["within"],
                                repeated_tail=x["tail"] and y["tail"])
        return dict(groups=history, selected=len(history), results=result)
    require(len(groups) == limit, "retry required")
    return dict(groups=history, selected=None, results={})
