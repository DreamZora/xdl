"""Recompute timing windows and cross-check the separate peak and mutation runs."""
import json

from ..stage74.report import require
from ..stage82delivery import read
from ..stage83edge.__main__ import review as check_edges
from ..stage83perf import groups, PHASES as WORKLOADS, reference, RSS_ORDERS
from ..stage83perf.report import verify_rows, window
from . import BASE, FORMATS, HERE, PHASES, SYSTEMS, TRIAL


def verify_profile(data):
    programs = data["programs"]
    require(programs == {
        "base": BASE, "trial": TRIAL,
        "base-probe": "e13e4a034da225af27c126725193e1ea92020500f74e0cc8440a13924b7f9ee6",
        "trial-probe": "fa7fc9d1c1556db699d5cd32b445afd4d9b3b5de53e95fe0ec5b9b001c5f5117",
    }, "unexpected binaries")
    faults = data["mutations"]
    priority = {"overridden": "mismatch in options", "parameters": "Pair parameter W",
                "wires": "Pair.a expected references"}
    require(priority.keys() <= faults.keys() and len(faults) == 24, "missing mutation")
    for key, msg in faults.items():
        require("E_STALE_MAP" in msg and priority.get(key, "mismatch in definitions") in msg,
                "first error")
    require(data["systems"].keys() == SYSTEMS.keys(), "missing system")
    history = read(HERE.parent / "stage83legacy/rc2/runs/runs.json.gz")
    for name, item in data["systems"].items():
        files = item["files"]
        require(set(files) == {*FORMATS, "netmap"}, "missing output")
        for key, stamp in files.items():
            require(stamp["bytes"] == history["cases"][name]["files"][key]["bytes"]
                    and len(stamp["sha256"]) == 64, "output")
        receipt = item["receipt"]
        require(receipt["base"] == receipt["trial"] and json.loads(receipt["base"])
                == dict(ok=True, top=SYSTEMS[name], verified=["map", *FORMATS]), "verification")
        for role in ("base", "trial"):
            peak = item["peak_kib"][role]
            require(peak["netmap"] > 0 and peak["verify"] > 0, "missing peak")
            profile = item["profile"][role]
            require(set(profile) == set(PHASES), "missing phase")
            prev = 0
            for phase in PHASES:
                current, high = profile[phase]
                require(0 < current <= high and prev <= high, "invalid high water")
                prev = high


def timed_windows(pair, memory, summary):
    """Re-evaluate measurements using the stage 83 metrics and 88a identities."""
    source = "73fee0d1f223c77e3db69cd34c8b71320c952452a2baacc7d3fa1b7b8cc45a01"
    require(summary["source"] == source and summary["rust"].startswith("rustc 1.99.0 "), "trial source")
    expected = dict(**reference(), binaries=[BASE, TRIAL], source=source, rust=summary["rust"])
    for evidence in [*pair, memory]:
        require(all(evidence[k] == v for k, v in expected.items()), "identity or input mismatch")
    require(len(pair) == 2 and pair[0]["preflight"] != pair[1]["preflight"]
            and pair[0]["policy"] == pair[1]["policy"], "mixed windows")
    windows = [window(row, i) for i, row in enumerate(pair)]
    require(summary["binaries"] == [BASE, TRIAL] and windows == summary["windows"]
            and summary["quiet"] == all(w["quiet"] for w in windows), "stale summary")
    require(memory["cpu"] == 12 and memory["runs"].keys() == WORKLOADS.keys(), "peak series")
    risk = []
    original_stop = []
    for name, runs in memory["runs"].items():
        for peak in verify_rows(runs, name, RSS_ORDERS):
            require(type(peak) is int and peak > 0, "invalid peak")
        for group, phases in groups(name).items():
            peaks = {k: max(r["values"][k][phase] for r in runs for phase in phases) for k in "ABR"}
            regression = peaks["B"] > 1.10 * max(peaks["A"], peaks["R"])
            result = dict(peak_kib=peaks, peak_risk=regression)
            if regression:
                risk.append([name, group, "rss"])
                original_stop.append([name, group, "rss"])
            if name == "r6c" and group == "verify" and peaks["B"] > .8 * min(peaks["A"], peaks["R"]):
                risk.append([name, group, "memory target"])
            for key in ("wall", "cpu_ns"):
                stats = [w["results"][name][group][key] for w in windows]
                direct = stats[0]["direction"]
                if direct != stats[1]["direction"]:
                    direct = "uncertain"
                tail = all(s["tail"] for s in stats)
                result[key] = dict(direction=direct, equivalent=all(s["within"] for s in stats),
                                   repeated_tail=tail)
                unstable = any(s["ratio"] > max(1.05, s["noise"]) or s["noise"] > 1.10 for s in stats)
                if unstable or tail:
                    risk.append([name, group, key])
                demanding = group in {"delivery", "verify", "reordered"}
                if tail or (direct != "faster" if demanding else unstable):
                    original_stop.append([name, group, key])
            require(summary["results"][name][group] == result, "decision mismatch")
    require(original_stop == summary["stop"], "missing stop reason")
    return risk


def check(folder):
    edge = read(folder / "edge.json.gz")
    require(edge["programs"] == [BASE, TRIAL], "wrong edge pair")
    check_edges(edge)
    verify_profile(read(folder / "peak.json"))
    pair = [read(folder / f"{n}.json.gz") for n in (1, 2)]
    return timed_windows(pair, read(folder / "rss.json.gz"), read(folder / "summary.json"))


if __name__ == "__main__":
    print(json.dumps(dict(risks=check(HERE / "results"))))
