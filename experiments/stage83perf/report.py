"""Recompute the preregistered map experiment, retaining shared-host limitations."""
import argparse
import json
from math import sqrt
from pathlib import Path
import re

from ..stage78perf import choose, occupied
from ..stage79a import ORDERS, PHASES, statistics
from ..stage82cpu import CORES
from ..stage82delivery import interval, read
from . import BASE, EXTRA, RSS_ORDERS, groups, reference, require


def environment(row, index, elapsed, wait):
    cpu, sibling = CORES[index]
    env = row["preflight"]
    choose(env)  # Validate the three preflight windows and CPU topology.
    require(all(group in env["groups"] for group in CORES) and row["cpu"] == cpu
            and row["monitor"] == [CORES[1-index][0]], "core assignment")
    require(row["policy"] and row["policy"] == row["end_policy"], "frequency policy")
    ticks = [w["ticks"][str(c)] for w in env["windows"] for c in (cpu, sibling)]
    live = row["samples"]
    require(len(live) > 1 and 0 <= live[0]["seconds"] < 1.5
            and live[-1]["seconds"]*1e9 >= elapsed, "incomplete monitoring")
    active = []
    for i, sample in enumerate(live):
        if i:
            require(0 < sample["seconds"]-live[i-1]["seconds"] < 1.5, "monitor gap")
        if i and (i % 5 == 0 or i == len(live)-1):
            require(set(sample.get("siblings", {})) == {str(sibling)}, "missing sibling")
            tick = sample["siblings"][str(sibling)]
            require(0 <= tick["idle"] <= tick["total"] and tick["total"] > 0, "bad tick")
            active.append(tick)
    host = live + [s for w in env["windows"] for s in w["samples"]]
    require(not any(s["unreadable"] or s["load1"] < 0 for s in host), "incomplete process survey")
    load = max(s["load1"] for s in host)
    tools = sorted({name for s in host for name in s["processes"]})
    idle = all(10*t["idle"] > 9*t["total"] for t in ticks+active)
    return dict(cpu=cpu, monitor=row["monitor"], peak_load=load, tools=tools,
                preflight_busy=max(map(occupied, ticks)), sibling_busy=max(map(occupied, active)),
                max_wait_fraction=wait, quiet=not tools and load < 8 and idle and wait < .01)


def metrics(series):
    item = statistics(series)
    low, high = interval([b/sqrt(a*r) for a, b, r in series])
    a, b, r = (item["p50_p95"][k][1] for k in "ABR")
    return dict(**item, bounds=[low, high], within=.95 < low and high < 1.05 and item["noise"] <= 1.10,
                tail=b > max(a, r)*max(1.10, item["noise"]))


def verify_rows(runs, name, orders):
    require([r["order"] for r in runs] == orders, "incomplete permutations")
    for r in runs:
        require(set(r["values"]) == set("ABR"), "missing program")
        for phases in r["values"].values():
            require(set(phases) == {*PHASES[name], "verify", *EXTRA}, "missing command")
            yield from phases.values()


def window(row, index, *, workloads=PHASES):
    require(row["runs"].keys() == workloads.keys(), "missing workload")
    results = {}
    elapsed = 0
    waits = []
    for name, runs in row["runs"].items():
        for s in verify_rows(runs, name, ORDERS):
            require(s["private_core"] is True and s["affinity"] == [row["cpu"]] and s["cpu"] == row["cpu"]
                    and min(s["wall"], s["cpu_ns"]) > 0 and 0 <= s["wait"] <= s["wall"], "bad accounting")
            elapsed += s["wall"]
        results[name] = {}
        for group, phases in groups(name).items():
            totals = {key: [[sum(r["values"][k][phase][key] for phase in phases) for k in "ABR"]
                            for r in runs] for key in ("wall", "cpu_ns", "wait")}
            wait = {k: sum(r[i] for r in totals["wait"])/sum(r[i] for r in totals["wall"])
                    for i, k in enumerate("ABR")}
            waits.extend(wait.values())
            results[name][group] = dict(wait_fraction=wait, wall=metrics(totals["wall"]),
                                        cpu_ns=metrics(totals["cpu_ns"]))
    return dict(**environment(row, index, elapsed, max(waits)), results=results)


def summarize(pair, memory, *, n4b_only=False):
    workloads = {"n4b": PHASES["n4b"]} if n4b_only else PHASES
    expected = reference()
    identity = {k: pair[0][k] for k in ("binaries", "source", "rust")}
    a, b = identity["binaries"]
    require(a == BASE and a != b and identity["rust"].startswith("rustc ")
            and all(re.fullmatch("[0-9a-f]{64}", s) for s in (b, identity["source"])), "program identity")
    for row in [*pair, memory]:
        require(all(row[k] == v for k, v in {**expected, **identity}.items()), "changed inputs or programs")
    require(len(pair) == 2 and pair[0]["policy"] == pair[1]["policy"]
            and pair[0]["preflight"] != pair[1]["preflight"], "mixed windows")
    windows = [window(row, i, workloads=workloads) for i, row in enumerate(pair)]
    require(memory["cpu"] == 12 and memory["runs"].keys() == workloads.keys(), "wrong peak series")
    decisions, stop = {}, []
    for name, runs in memory["runs"].items():
        for v in verify_rows(runs, name, RSS_ORDERS):
            require(type(v) is int and v > 0, "bad independent peak")
        decisions[name] = {}
        for group, phases in groups(name).items():
            peak = {k: max(r["values"][k][phase] for r in runs for phase in phases) for k in "ABR"}
            risk = peak["B"] > 1.10*max(peak["A"], peak["R"])
            item = decisions[name][group] = dict(peak_kib=peak, peak_risk=risk)
            if risk:
                stop.append([name, group, "rss"])
            for key in ("wall", "cpu_ns"):
                both = [w["results"][name][group][key] for w in windows]
                d = both[0]["direction"]
                direction = d if d == both[1]["direction"] else "uncertain"
                tail = all(v["tail"] for v in both)
                item[key] = dict(direction=direction, equivalent=all(v["within"] for v in both),
                                 repeated_tail=tail)
                if group in ("delivery", "verify", "reordered"):
                    failed = direction != "faster"
                else:
                    failed = any(v["ratio"] > max(1.05, v["noise"]) or v["noise"] > 1.10 for v in both)
                if failed or tail:
                    stop.append([name, group, key])
    return dict(**identity, windows=windows, results=decisions, stop=stop,
                quiet=all(w["quiet"] for w in windows))


def collect(folder, *, n4b_only=False):
    return summarize([read(folder/f"{i}.json.gz") for i in (1, 2)], read(folder/"rss.json.gz"), n4b_only=n4b_only)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("directory", type=Path)
    cli.add_argument("--n4b-only", action="store_true")
    args = cli.parse_args()
    print(json.dumps(collect(args.directory, n4b_only=args.n4b_only), sort_keys=True, indent=2))
