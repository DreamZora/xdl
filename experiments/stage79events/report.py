"""Offline completeness checks and descriptive paired medians."""
import argparse
import json
from math import ceil, exp, log, sqrt
from pathlib import Path
from statistics import median

from ..stage74edits import FORMAL
from ..stage78perf import choose
from ..stage79a import ORDERS
from . import HERE, archived, edits, events, read, require


def exclude(row):
    env = row["preflight"]
    choice = choose(env)
    require(row["cpu"] == choice["best_group"][0], "different physical core")
    problems = set(choice["reasons"])
    if row["policy"] != row["end_policy"]:
        problems.add("policy")
    observations = row["samples"]
    require(len(observations) >= 2, "missing load samples")
    for j, sample in enumerate(observations):
        if sample["processes"] or sample["unreadable"]:
            problems.add("concurrent-tools-or-unreadable")
        if sample["load1"] >= len(env["available"])/4:
            problems.add("host-load")
        if j and not 0 < sample["seconds"]-observations[j-1]["seconds"] < 1.5:
            problems.add("sampling-gap")
        if (j and j % 5 == 0) or j == len(observations)-1:
            require(set(sample["siblings"]) == set(map(str, choice["best_group"][1:])),
                    "missing sibling ticks")
            if any(not 0 <= v["idle"] <= v["total"] or 10*v["idle"] <= 9*v["total"]
                   for v in sample["siblings"].values()):
                problems.add("core-occupancy")
    return sorted(problems)


def paired(rows, valid):
    series = {k: [r[k] for r in rows] for k in "ABR"}
    require(len(rows) in (12, FORMAL) and min(map(min, series.values())) > 0, "invalid timing")
    noise = exp(median(abs(log(r["A"]/r["R"])) for r in rows))
    mid = median(r["B"]/sqrt(r["A"]*r["R"]) for r in rows)
    ratios = [median(r["B"]/r[k] for r in rows) for k in "AR"]
    slower = sum(r["B"] > max(r["A"], r["R"]) for r in rows)
    faster = sum(r["B"] < min(r["A"], r["R"]) for r in rows)
    decision = "uncertain"
    minimum = 10 if len(rows) == 12 else 81
    band = max(1.05, noise)
    if valid and noise <= 1.10:
        if mid > band and min(ratios) > 1 and slower >= minimum:
            decision = "slower"
        if mid < 1/band and max(ratios) < 1 and faster >= minimum:
            decision = "faster"
    points = {k: [median(v), sorted(v)[ceil(.95*len(rows))-1]] for k, v in series.items()}
    tail = {}
    for k in "AR":
        center = points[k][0]
        spread = median(abs(t-center) for t in series[k])
        limit = max(.05, 3*spread/center) if len(rows) == FORMAL else max(.1, noise-1)
        tail[k] = points["B"][1] > points[k][1]*(1+limit)
    return dict(ratio=mid, noise=noise, references=ratios, slower=slower, faster=faster,
                p50_p95=points, tail_review=tail, direction=decision)


def replay(row, baseline):
    require(row["identity"] == baseline["cases"]["r8"]["input"], "different input")
    require(row["fault"]["mark"] == baseline["cases"]["r8"]["fault"]["mark"], "first mismatch")
    for label, key in (("A", "base"), ("B", "test")):
        tools = dict(row["programs"][label])
        extra = tools.pop("timing")
        require(tools == baseline["tools"][key] and tools["probe"] == extra["original"], "tools")
    require([r["order"] for r in row["events"]] == ORDERS, "wrong event order")
    observations = {}
    for r in row["events"]:
        require(set(r["values"]) == set("ABR"), "missing identity")
        for data in r["values"].values():
            require(set(data) == {"ordinary", "split", "session"}, "missing event measurement")
            for k, v in data.items():
                require(v["cpu"] == row["cpu"] and v["cpu_ns"] > 0 and v["rss"] > 0
                        and v["wait_ns"] >= 0 and v["wall_ns"] > 0, "invalid child accounting")
                if k != "session":
                    events.validate_phases(v["phases"], k == "split")
            v = data["session"]
            require(sum(v[k+"_ns"] for k in ("send", "initial", "receive")) == v["wall_ns"]
                    and v["checked_ns"] == v["wall_ns"]+v["validate_ns"], "incorrect V1 boundaries")
            for key in ("checksum", "request", "reply"):
                require(observations.setdefault(key, v[key]) == v[key], "different session reply")


def summarize(row):
    problems = exclude(row)
    replay(row, archived())
    edits.verify(row["edits"], row["cpu"])
    result = {}
    for label, column, key in (("kernel", "ordinary", "kernel_ns"), ("session", "session", "wall_ns")):
        seq = []
        for triplet in row["events"]:
            values = triplet["values"]
            seq.append({k: (v[column] if column == "session" else v[column]["phases"])[key]
                        for k, v in values.items()})
        result[label] = paired(seq, not problems)
    chains = {}
    for obs in row["edits"]["rows"]:
        if obs["round"]:
            k = obs["step"]+"."+obs["mode"]
            chains.setdefault(k, {}).setdefault(obs["round"], {})[obs["label"]] = obs["checked_ns"]
    for k, series in chains.items():
        result[k] = paired(list(series.values()), not problems)
    parts = {}
    events_b = [r["values"]["B"] for r in row["events"]]
    for key in ("ordinary", "split", "session"):
        values = [v[key] for v in events_b]
        parts[key] = {k: median(v[k] for v in values)
                      for k in values[0] if k.endswith("_ns")}
        if key != "session":
            parts[key].update({k: median(v["phases"][k] for v in values)
                               for k in values[0]["phases"]})
    return dict(excluded=problems, cpu=row["cpu"], comparisons=result, candidate_ns=parts)


def report(work):
    windows = [read(work/f"{i}.json.gz") for i in (1, 2)]
    for field in ("identity", "programs", "fault"):
        require(windows[0][field] == windows[1][field], "mismatched windows")
    require(windows[0]["edits"]["replies"] == windows[1]["edits"]["replies"], "changed replies")
    results = [summarize(row) for row in windows]
    return dict(programs=windows[0]["programs"], windows=results)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("directory", type=Path, default=HERE, nargs="?")
    args = cli.parse_args()
    summary = report(args.directory)
    print(json.dumps(summary, indent=2, sort_keys=True))
