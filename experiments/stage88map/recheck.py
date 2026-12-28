"""Recompute each independent pair in full. Never pool windows or choose a subset."""
import json
from statistics import median

from ..stage74.report import require
from ..stage82delivery import read
from ..stage83perf import reference
from . import FORMATS, HERE
from .limits import MODES, ORDERS, PROGRAMS, TOPS, verify_result
from .review import timed_windows


def window_report(folder):
    windows = [read(folder / f"{n}.json.gz") for n in (1, 2)]
    peaks = read(folder / "rss.json.gz")
    summary = read(folder / "summary.json")
    risks = timed_windows(windows, peaks, summary)
    return windows, peaks, dict(risks=risks, stop=summary["stop"], quiet=summary["quiet"])


def compare(first, second):
    a, baseline, historical = window_report(first)
    b, follow, current = window_report(second)
    require(all(x["preflight"] != y["preflight"] and x["runs"] != y["runs"]
                for x in a for y in b) and baseline["runs"] != follow["runs"], "reused measurement")
    return dict(initial=historical, repeat=current)


def boundary(data):
    require(data["programs"] == PROGRAMS and data["cases"].keys() == TOPS.keys(), "missing input")
    samples = data["monitor_samples"]
    require(data["cpu"] == 12 and data["monitor"] == [10] and len(samples) > 1
            and not any(r["unreadable"] for r in samples), "missing monitoring")
    result = {}
    for name, top in TOPS.items():
        case = data["cases"][name]
        require(set(case["files"]) == {*FORMATS, *MODES}, "missing artifacts")
        require(len({case["files"][m]["sha256"] for m in MODES}) == len(MODES), "same stale map")
        if name == "single":
            expected = {"Ram.xdl": "6250a741bd1d5e217c605867303e1c66a3c836ada2fc16a9fe2cc50589b5e4d8"}
            require(set(case["coverage"]) == {"Ram"}, "not a single definition")
        else:
            original = reference()["cases"][name]
            inputs = original["inputs"]
            expected = dict([*inputs["sources"], *inputs["images"].values()])
            frozen = original["artifacts"]
            require({**{f: case["files"][f] for f in FORMATS}, "netmap": case["files"]["active"]}
                    == frozen, "changed R6c")
        require(case["inputs"] == expected, "changed inputs")
        keys = {"gates_cells", "gates_wires", "rtlil_cells", "rtlil_wires"}
        require(all(set(d) == keys for d in case["coverage"].values()), "missing tables")
        rows = [row for counts in case["coverage"].values() for row in counts.values()]
        require(all(0 <= moved <= n for n, moved in rows) and sum(v for _, v in rows) > 0,
                "no real change")
        require(set(case["results"]) == {*MODES, "truncated"}, "missing diagnosis")
        for mode, reply in case["results"].items():
            verify_result(mode, top, reply)
        series = case["samples"]
        require([(s["mode"], s["role"]) for s in series]
                == [(m, r) for order in ORDERS for m in MODES for r in order], "unbalanced limits")
        require(all(min(s["wall_ns"], s["cpu_ns"], s["peak_kib"]) > 0 for s in series), "bad cost")
        result[name] = {}
        for mode in MODES:
            values = result[name][mode] = {}
            for role in PROGRAMS:
                points = [v for v in series if v["mode"] == mode and v["role"] == role]
                values[role] = dict(peak_kib=max(v["peak_kib"] for v in points),
                                    wall_ms=median(v["wall_ns"] for v in points) / 1e6,
                                    cpu_ms=median(v["cpu_ns"] for v in points) / 1e6)
    return result


if __name__ == "__main__":
    assessment = compare(HERE / "results", HERE / "repeat")
    assessment["boundary"] = boundary(read(HERE / "repeat/limits.json.gz"))
    print(json.dumps(assessment, indent=2))
