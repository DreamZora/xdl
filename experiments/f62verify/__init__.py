"""Preserve the original mixed request order and distinguish tails from throughput."""
from statistics import median

from ..release_perf import BASE, HERE as RELEASE, PINNED
from ..stage72 import require
from ..stage74 import digest
from ..stage83legacy import read
from ..stage87decode.report import distribution
from ..stage87mixed import CASES
from ..stage87mixed.__main__ import CPUS, KEYS, LABELS
from ..stage87mixed.report import LONG, summarize

VERSION = "1.0.1"
ORIGINAL = RELEASE / "results/mixed.json.gz"
ORIGINAL_SHA = "f86625b33663ac3ac02bf904c98c2d6903c22fa0533661bef26b3eea24871af0"
SEVEN = ("10.alu.cold", "10.event.reuse", "10.mixed.reuse", "12.alu.cold",
         "12.event.source", "12.pipe.cold", "12.pipe.source")


def identities(compiler, llvm):
    require(len({compiler, llvm, BASE, PINNED["fast"], PINNED["llvm"]}) == 5, "reused compiler")
    for value in (compiler, llvm):
        require(len(value) == 64 and value != "0"*64 and
                all(c in "0123456789abcdef" for c in value), "invalid program hash")
    return dict(base=BASE, repeat=BASE, fast=compiler, llvm=llvm)


def original():
    require(digest(ORIGINAL) == ORIGINAL_SHA, "1.0.0 replay changed")
    return read(ORIGINAL)


def absolute(values):
    limit = max(values["base"], values["repeat"])
    delta = values["fast"] - limit
    return dict(**values, delta=delta, pct=100*delta/limit if limit else None)


def comparisons(rows, cpus=CPUS):
    """Keep all five circuits and phases. Only wall P95 and maximum VmHWM use 5%."""
    result = {}
    for cpu in cpus:
        for name in CASES:
            group = [row for row in rows if row["case"] == name and row["cpu"] == cpu]
            summary = summarize(group)
            by_label = {label: [r["timings"] for r in group if r["label"] == label] for label in LABELS}
            for key in KEYS:
                step = summary[key]

                def values(metric, statistic):
                    return {k: statistic([r[key][metric] for r in series]) for k, series in by_label.items()}

                point = result[f"{cpu}.{name}.{key}"] = dict(
                    wall_p95_ns=absolute({k: v["p95"] for k, v in step["wall_ns"].items()}),
                    wall_median_ns=absolute({k: v["p50"] for k, v in step["wall_ns"].items()}),
                    peak_kib=absolute(step["peak_kib"]),
                    p95_risk=step["tail"]["risk"], peak_risk=step["peak"]["risk"])
                for metric in ("cpu", "wait"):
                    point[metric+"_p95_ns"] = absolute(values(metric, lambda v: distribution(v)["p95"]))
                if key in LONG:
                    point["long"] = {m: dict(**step[m], median_ns=values(m, median)) for m in ("wall", "cpu")}
    return result
