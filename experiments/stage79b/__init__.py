"""Offline validation for the diagnostic crossover, independent of release thresholds."""
import gzip
import json
from math import sqrt
from pathlib import Path
from statistics import median

from ..stage74 import digest
from ..stage74.report import require
from ..stage79a import PHASES, ORDERS as PERMUTATIONS

HERE = Path(__file__).resolve().parent
REV = "164811ae6cbbae742a95b306e83bb3e6a7b2fc3e6dee9e52eed8567b61d7bba7"
ORDERS = PERMUTATIONS[:7]


def phases(name, mode):
    *formats, mapping = PHASES[name]
    keys = ["cli", "build"]
    if mode == "verify":
        keys += ["map_read", "parse", "input_drop"]
    keys += ["origins", "map_sv", "map_v", "metadata"]
    if mapping == "netmap":
        keys += ["map_rtlil", "map_gates"]
    if mode == "emit":
        keys += ["encode", "emit_drop", "write"]
    else:
        keys += ["compare", "current_drop"]
        for kind in sorted(formats):
            keys.extend(prefix + "_" + kind for prefix in ("render", "read", "check", "file_drop"))
        keys.append("saved_drop")
    return keys + ["finish"]


def summarize(samples):
    # Each stage is a non-overlapping part of a single probe process.
    a, b, r = ([row[k] for row in samples] for k in "ABR")
    spans = [dict(s["spans"]) for s in b]

    def stats(labels):
        ns = [sum(row[k] for k in labels) for row in spans]
        return [round(median(ns)/1e6, 4),
                round(100 * median(n/p["wall"] for n, p in zip(ns, b, strict=True)), 3)]

    groups = {"map": [k for k in spans[0] if k in ("metadata", "origins")
                      or k.startswith("map_") and k != "map_read"],
              "drop": [k for k in spans[0] if "_drop" in k],
              "render": [k for k in spans[0] if k.startswith("render_")]}
    return dict(wall_ms=[round(median(p["wall"] for p in series)/1e6, 3) for series in (a, b, r)],
                peak_mib=[round(max(p["rss"] for p in series)/1024, 2) for series in (a, b, r)],
                probe_ratio=round(median(y["wall"]/sqrt(x["wall"]*z["wall"])
                                         for x, y, z in zip(a, b, r, strict=True)), 4),
                baseline_noise=round(median(max(x["wall"], z["wall"])/min(x["wall"], z["wall"])
                                            for x, z in zip(a, r, strict=True)), 4),
                groups={key: stats(keys) for key, keys in groups.items()},
                stages={key: stats([key]) for key in spans[0]})


def check(row):
    require(row["revision"] == REV and row["patch"] == digest(HERE/"probe.patch"), "probe source")
    require(len(set(row["binaries"])) == len(row["binaries"]) == 2, "programs")
    require(row["policy"] == row["end_policy"], "frequency policy")
    archived = json.loads(gzip.decompress((HERE.parent/"stage79a/1.json.gz").read_bytes()))["cases"]
    require(set(row["runs"]) == set(row["cases"]) == set(PHASES), "case list")
    reports = {}
    for name, runs in row["runs"].items():
        ref = archived[name]
        meta = row["cases"][name]
        require({k: v for k, v in meta.items() if k != "controls"}
                == {k: v for k, v in ref.items() if k != "controls"}, "79a identity")
        controls = meta["controls"]
        require(set(controls) == set(ref["controls"]) | {"duplicate key", "recursion limit"}
                and ref["controls"].items() <= controls.items()
                and len(set(controls.values())) == 5
                and all(len(bytes.fromhex(v)) == 32 for v in controls.values()), "controls")
        require([r["order"] for r in runs] == ORDERS, "missing or reordered triplets")
        for run in runs:
            require(set(run["values"]) == set("ABR") and run["load"]["load1"] >= 0, "triplet")
            for label, pair in run["values"].items():
                require(set(pair) == {"emit", "verify"}, "partial pair")
                for mode, data in pair.items():
                    require(data["cpu"] == row["cpu"] and data["wall"] > 0 and data["rss"] > 0
                            and data["cpu_ns"] > 0 and data["wait"] >= 0, "process")
                    require(("spans" in data) == (label == "B"), "probe identity")
                    if label == "B":
                        marks, ns = zip(*data["spans"], strict=True)
                        require(list(marks) == phases(name, mode), "phase sequence")
                        require(all(type(n) is int and n >= 0 for n in ns)
                                and 0 < sum(ns) <= data["wall"], "invalid spans")
        reports[name] = {mode: summarize([{k: pair[mode] for k, pair in r["values"].items()}
                                          for r in runs]) for mode in ("emit", "verify")}
    return reports
