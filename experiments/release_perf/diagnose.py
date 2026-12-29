"""Audit direct and ready observations without replacing the original mixed results."""
import argparse
from itertools import product
from pathlib import Path
from statistics import median

from ..integration.replay.diagnose import describe
from ..stage72 import encode, require
from ..stage83legacy import read
from ..stage87mixed.__main__ import LABELS
from ..stage87mixed.checks import fingerprints
from . import HERE, PINNED
from .cold import CASES, CPUS, MODES, first_three, schedule
from .report import review


def diagnose(data):
    require(data["programs"] == PINNED and data["inputs"] ==
            {n: fingerprints(first_three(n)) for n in CASES}, "diagnostic inputs")
    require(set(data["loads"]) == set(map(str, CPUS)), "diagnostic windows")
    keys = ("source", "cold", "reuse")
    groups = {item: {label: [] for label in LABELS} for item in product(CPUS, MODES, CASES, keys)}
    for (cpu, i, mode, name, label, values), expected in zip(data["rows"], schedule(), strict=True):
        require((cpu, i, mode, name, label) == expected and set(values) == set(keys), "ordering")
        for key, item in values.items():
            fields = ("cpu", "wait", "wall", "first", "tail") + (() if key == "source" else ("faults",))
            require(all(type(item[k]) is int and item[k] >= 0 for k in fields)
                    and item["wall"] == item["first"] + item["tail"] > 0
                    and item["response"] == data["inputs"][name][key][1], "diagnostic observation")
            groups[cpu, mode, name, key][label].append(item)
    results = {}
    for (cpu, mode, name, key), sample in groups.items():
        point = results[f"{cpu}.{mode}.{name}.{key}"] = {}
        for field in ("wall", "wait", "cpu"):
            point[field] = describe(sample, field)
        if key != "source":
            for field in ("cpu", "faults"):
                point[field+"_median"] = {k: median(r[field] for r in rows) for k, rows in sample.items()}
    return results


def explain(root):
    original = review(root)
    mixed = read(root / "mixed.json.gz")["samples"]
    observed = {}
    for cpu, name, step, kind in original["mixed"]["p95_or_peak"]:
        if kind == "tail":
            groups = {label: [r["timings"][step] for r in mixed
                              if str(r["cpu"]) == cpu and r["case"] == name and r["label"] == label]
                      for label in LABELS}
            observed[f"{cpu}.{name}.{step}"] = {k: describe(groups, k) for k in ("wall", "cpu", "wait")}
    return dict(original=observed, short_only=diagnose(read(root / "cold.json.gz")))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("work", type=Path, nargs="?", default=HERE / "results")
    print(encode(explain(cli.parse_args().work)).decode(), end="")
