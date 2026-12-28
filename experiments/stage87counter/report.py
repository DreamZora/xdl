"""Recompute paired medians and same-build noise. No fresh benchmark here."""
import argparse
from itertools import permutations
from pathlib import Path
from statistics import median

from ..stage72 import encode, require
from ..stage74 import order
from ..stage83legacy import HERE as LEGACY, read
from . import COMMITS, PHASES

MODES = ("buffer", "stream", "probe")
CORES = (10, 12)
LABELS = ("base", "test", "repeat")


def baseline():
    original = read(LEGACY / "rc2/runs/runs.json.gz")
    return (original["cases"]["counter"]["input"],
            {k: v["compiler"] for k, v in original["tools"].items()})


def schedule():
    modes = list(permutations(MODES))
    for cpu in CORES:
        for i in range(1, 13):
            for mode in modes[(i-1) % len(modes)]:
                for label in order(0, i):
                    yield cpu, i, mode, label


def compare(values):
    def ratios(a, b):
        return [(y/x-1)*100 for x, y in zip(values[a], values[b], strict=True)]
    return dict(median_ns={k: median(v) for k, v in values.items()},
                p95_ns={k: max(v) for k, v in values.items()},
                delta_pct=round(median(ratios("base", "test")), 3),
                noise_pct=round(median(map(abs, ratios("base", "repeat"))), 3),
                alternate_pct=round(median(ratios("repeat", "test")), 3))


def summary(rows, mode):
    def metric(k):
        return compare({label: [r["metrics"][k] for r in rows if r["label"] == label]
                        for label in LABELS})
    result = {k: metric(k) for k in ("wall", "first", "tail", "cpu")}
    result["rss_kib"] = {label: max(r["metrics"]["rss_kib"] for r in rows if r["label"] == label)
                         for label in LABELS}
    result["worst_wait_pct"] = round(max(100*r["metrics"]["wait"]/r["metrics"]["wall"]
                                         for r in rows), 3)
    if mode == "probe":
        result["phases"] = {k: compare({label: [r["metrics"]["phases"][k] for r in rows
                                                if r["label"] == label] for label in LABELS})
                            for k in PHASES}
    return result


def audit(data):
    info, tools = baseline()
    require(data["tools"] == tools and data["input"] == info, "program or stimulus changed")
    probes = data["probes"]
    require(all(probes[k]["commit"] == rev and len(probes[k]["compiler"]) == 64
                for k, rev in COMMITS.items()) and probes["base"]["patched"] == probes["test"]["patched"]
            and probes["base"]["compiler"] != probes["test"]["compiler"], "probe identity")
    event = dict(index=12289, signal="value", phase="after", kind="sample", actual=5, expected=4,
                 inputs=dict(clear=0, enable=1, rst=0))
    require(data["controls"] == {m+"."+k: event for m in MODES for k in COMMITS}, "first error")
    rows = data["samples"]
    require([(r["core"], r["round"], r["mode"], r["label"]) for r in rows] == list(schedule()),
            "missing or reordered measurement")
    require(set(data["loads"]) == {f"{c}.{i}" for c in CORES for i in range(1, 13)}, "load")
    for row in rows:
        r = row["metrics"]
        require(all(type(r[k]) is int and r[k] > 0 for k in ("first", "tail", "cpu", "rss_kib"))
                and r["wait"] >= 0 and r["wall"] == r["first"] + r["tail"], "invalid timing")
        if row["mode"] == "probe":
            require(r["rows"] == info["rows"] and set(r["phases"]) == set(PHASES)
                    and all(type(t) is int and t > 0 for t in r["phases"].values()), "probe phases")
        else:
            require("phases" not in r, "unexpected instrumentation")
    return {str(cpu): {mode: summary([r for r in rows if r["core"] == cpu and r["mode"] == mode], mode)
                       for mode in MODES} for cpu in CORES}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("samples", type=Path)
    print(encode(audit(read(cli.parse_args().samples))).decode(), end="")
