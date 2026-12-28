"""Recalculate diagnostic deltas and stop conditions, without release claims."""
import gzip
import json
from math import sqrt
from pathlib import Path
from statistics import median

from ..stage74 import digest
from ..stage74.report import require
from ..stage79b import ORDERS, HERE as PREV, REV

HERE = Path(__file__).resolve().parent
MODES = ("canonical", "whitespace", "stale", "duplicate")


def statistics(runs):
    require([r["order"] for r in runs] == ORDERS, "triplets")
    for row in runs:
        require(row["load"]["load1"] >= 0 and set(row["values"]) == set("ABR"), "samples")
        for rec in row["values"].values():
            require(all(rec[k] > 0 for k in ("cpu_ns", "wall", "rss")), "metric")
    walls = [[r["values"][k]["wall"] for k in "ABR"] for r in runs]
    noise = median(max(a, r)/min(a, r) for a, _, r in walls)
    factor = median(b/sqrt(a*r) for a, b, r in walls)
    by_exe = list(zip(*walls, strict=True))
    peak = [max(run["values"][k]["rss"] for run in runs) for k in "ABR"]
    tails = list(map(max, by_exe))
    return dict(factor=factor, noise=noise, p50_ms=[median(col)/1e6 for col in by_exe],
                p95_ms=[v/1e6 for v in tails], peak_mib=[v/1024 for v in peak],
                tail_risk=tails[1] > max(1.05, noise)*max(tails[0], tails[2]),
                rss_risk=peak[1] > 1.05*max(peak[0], peak[2]))


def review(data):
    ref = json.loads(gzip.decompress((PREV/"samples.json.gz").read_bytes()))
    require(data["revision"] == REV and data["patch"] == digest(HERE/"trial.patch"), "revision")
    base, test = data["binaries"]
    require(base == ref["binaries"][0] and base != test, "binaries")
    require(data["policy"] == data["end_policy"] and data["rust"] == ref["rust"], "tools")
    require(data["cases"] == ref["cases"] and set(data["runs"]) == set(ref["cases"]), "controls")
    result = {}
    stop = []
    for name, cases in data["runs"].items():
        require(set(cases) == set(MODES) and len({c["input"] for c in cases.values()}) == 4, "modes")
        kind = "netmap" if name == "r6c" else "map"
        require(cases["canonical"]["input"] == ref["cases"][name]["artifacts"][kind]["sha256"],
                "canonical")
        result[name] = {}
        for mode in MODES:
            stats = result[name][mode] = statistics(cases[mode]["runs"])
            fail = (stats["factor"] >= .95 if mode in MODES[:2]
                    else stats["factor"] > max(1.05, stats["noise"]))
            if fail or stats["tail_risk"] or stats["rss_risk"]:
                stop.append([name, mode])
    return dict(stop=stop, cases=result)


if __name__ == "__main__":
    print(json.dumps(review(json.loads(gzip.decompress((HERE/"samples.json.gz").read_bytes()))),
                     indent=2))
