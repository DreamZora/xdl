"""Explain the original first-request tails without changing either decision."""
import argparse
from itertools import product
from statistics import median

from ...stage72 import encode, require
from ...stage74 import digest
from ...stage83legacy import read
from ...stage87decode.report import trial
from ...stage87mixed.__main__ import CASES, LABELS, ROUNDS
from . import CPUS, archive
from .report import report


def describe(groups, key):
    series = {label: [r[key] for r in rows] for label, rows in groups.items()}
    ranks = {label: sorted(rows, key=lambda r: r[key])[(95*ROUNDS-1)//100]
             for label, rows in groups.items()}
    a, r, b = (ranks[k][key] for k in ("base", "repeat", "fast"))
    paired = None
    if min(series["base"] + series["repeat"]) > 0:
        stats = trial(series)
        del stats["faster"]  # The long-replay decision is inapplicable to startup.
        paired = dict(**stats, delta_ns=median(b-a for a, b in zip(series["base"], series["fast"])))
    return dict(paired=paired, ranked=ranks, p95_pct=100*(b/max(a, r)-1) if max(a, r) else None)


def diagnose(data, result):
    out = {}
    for mode, arm in result["arms"].items():
        points = out[mode] = {}
        for cpu, name in product(CPUS, CASES):
            groups = {k: [] for k in LABELS}
            for row in data["samples"]:
                if row["case"] == name and row["cpu"] == cpu and row["mode"] == mode:
                    source = row["timings"]["source"]
                    groups[row["label"]].append(dict(round=row["round"], **row["startup"],
                        **{k: v for k, v in source.items() if k != "response"}))
            name = f"{cpu}.{name}"
            point = points[name] = {}
            for key in ("cpu", "wait", "wall", "write", "to_first", "to_reply"):
                summary = point[key] = describe(groups, key)
                stats = arm["startup"]["groups"][name][key]["ns"]
                require(all(summary["ranked"][k][key] == stats[k]["p95"] for k in LABELS), "rank")
    return out


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--production", action="store_true")
    args = cli.parse_args()
    path = archive(args.production) / "samples.json.gz"
    result = report(production=args.production)
    data = read(path)
    require(digest(path) == result["sample_sha256"], "different samples")
    print(encode(diagnose(data, result)).decode(), end="")
