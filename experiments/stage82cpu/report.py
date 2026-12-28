"""Compute process CPU and wall-clock observations, preserving the quiet gate."""
import argparse
import json
from math import sqrt
from pathlib import Path

from ..stage78perf import choose, occupied
from ..stage79a import PHASES, ORDERS, statistics
from ..stage82delivery import read, reference, interval
from ..stage82delivery.memory import summary
from . import CORES, CPUS, HERE, require


def window(row, index, mode, *, expected=None):
    ref = reference() if expected is None else expected
    require(row["cases"] == ref["cases"] and row["binaries"] == ref["binaries"], "wrong reference")
    cpu, sibling = CORES[index]
    env = row["preflight"]
    choose(env)  # Check consistency of every CPU sample and topology.
    require(row["mode"] == mode and all(g in env["groups"] for g in CORES)
            and row["host_cpus"] == 32 and row["cpu"] == cpu
            and row["monitor"] == [CORES[1-index][0]], "wrong placement")
    require(row["policy"] == row["end_policy"], "power policy changed")
    if mode == "partition":
        require(env["available"] == CPUS and
                row["partitions"] == [["isolated", "10,12,26,28", "10,12,26,28"]]*360,
                "incomplete partition")
    else:
        require(mode == "shared" and not row["partitions"], "unexpected partition")
    before = [s for w in env["windows"] for s in w["samples"]]
    ticks = [w["ticks"][str(k)] for k in CORES[index] for w in env["windows"]]
    pre_busy = max(map(occupied, ticks))
    live = row["samples"]
    require(len(live) > 1 and 0 <= live[0]["seconds"] < 1.5, "missing monitor")
    busy = []
    for i, s in enumerate(live):
        if i:
            require(0 < s["seconds"]-live[i-1]["seconds"] < 1.5, "monitor gap")
        if (i and (i % 5 == 0 or i == len(live)-1)) or "siblings" in s:
            require(set(s["siblings"]) == {str(sibling)}, "wrong sibling")
            v = s["siblings"][str(sibling)]
            require(0 <= v["idle"] <= v["total"] and v["total"] > 0, "bad idle measurement")
            busy.append(occupied(v))
            ticks.append(v)
    host = before + live
    load = max(s["load1"] for s in host)
    tools = sorted({name for s in host for name in s["processes"]})
    require(not any(s["unreadable"] for s in host), "incomplete monitoring")
    require(row["runs"].keys() == PHASES.keys(), "missing case")
    results = {}
    wall = 0
    waits = []
    for name, formats in PHASES.items():
        trials = row["runs"][name]
        require([r["order"] for r in trials] == ORDERS, "wrong order")
        totals = {key: [] for key in ("wall", "cpu_ns", "wait")}
        for r in trials:
            require(set(r["values"]) == set("ABR"), "incomplete comparison")
            for values in r["values"].values():
                require(set(values) == {*formats, "verify"}, "missing phase")
                for s in values.values():
                    require(s["private_core"] is True and s["affinity"] == [cpu] and s["cpu"] == cpu
                            and min(s["cpu_ns"], s["wall"], s["rss"]) > 0 and 0 <= s["wait"] <= s["wall"],
                            "wrong compiler placement or accounting")
            for key, series in totals.items():
                series.append([sum(s[key] for s in r["values"][k].values()) for k in "ABR"])
        table = {}
        for key in ("wall", "cpu_ns"):
            series = totals[key]
            item = statistics(series)
            low, high = interval([b/sqrt(a*r) for a, b, r in series])
            a, b, r = (item["p50_p95"][k][1] for k in "ABR")
            item.update(bounds=[low, high], within=.95 < low and high < 1.05 and item["noise"] <= 1.10,
                        tail=b > max(a, r)*max(1.10, item["noise"]))
            table[key] = item
        wall += sum(map(sum, totals["wall"]))
        table["wait_fraction"] = {k: sum(r[i] for r in totals["wait"])/sum(r[i] for r in totals["wall"])
                                  for i, k in enumerate("ABR")}
        waits.extend(table["wait_fraction"].values())
        results[name] = table
    require(live[-1]["seconds"]*1e9 >= wall, "truncated monitor")
    # On a clock tick boundary a rounded 10% must never qualify.
    idle = all(10*t["idle"] > 9*t["total"] for t in ticks)
    quiet = not tools and load < 8 and idle and max(waits) < .01
    return dict(cpu=cpu, monitor=row["monitor"], peak_load=load, tools=tools, pre_busy=pre_busy,
                sibling_busy=max(busy), quiet=quiet, results=results)


def collect(folder, *, expected=None):
    windows = [read(folder/f"{i}.json.gz") for i in (1, 2)]
    require(windows[0]["policy"] == windows[1]["policy"], "policy mismatch")
    mode = folder.name
    receipt = {}
    if mode == "partition":
        release = read(folder/"release.json")
        minimum = sum(w["samples"][-1]["seconds"] +
                      sum(t["seconds"] for t in w["preflight"]["windows"]) for w in windows)
        require(release.get("cpus") == ",".join(map(str, CPUS))
                and type(release.get("exit")) is int and release["exit"] == 0, "wrong partition run")
        require(release["removed"] is True and release["before"] == release["after"] == "0-31"
                and type(release["elapsed"]) in (int, float)
                and 0 < minimum <= release["elapsed"] <= 600, "unverified cleanup")
        receipt["release"] = release
    observations = [window(w, i, mode, expected=expected) for i, w in enumerate(windows)]
    peaks = summary(read(folder/"rss.json"), expected=expected)
    results = {}
    for name in PHASES:
        items = results[name] = {}
        for key in ("wall", "cpu_ns"):
            a, b = [r["results"][name][key] for r in observations]
            items[key] = dict(equivalent=a["within"] and b["within"],
                              direction=a["direction"] if a["direction"] == b["direction"] else "uncertain",
                              tail_risk=a["tail"] and b["tail"])
    return dict(mode=mode, quiet=all(w["quiet"] for w in observations),
                windows=observations, results=results, memory=peaks, **receipt)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("directory", nargs="?", type=Path, default=HERE/"shared")
    print(json.dumps(collect(cli.parse_args().directory), indent=2, sort_keys=True))
