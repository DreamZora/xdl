"""Reconstruct every request, trace and error before inspecting ratios or tails."""
import argparse
from math import isfinite
from pathlib import Path

from ..stage72 import encode, require
from ..stage74 import encoded
from ..stage83legacy import read
from ..stage87decode.report import distribution, trial
from . import CASES, LENGTHS, fixture
from .__main__ import CPUS, KEYS, LABELS, TOOLS, engines, inputs, schedule
from .checks import fingerprints, sequence

LONG = ("long", "again")


def verify_controls(data, *, expected_tools=TOOLS):
    require(data["tools"] == expected_tools, "wrong program")
    require(set(data["controls"]) == set(data["inputs"]) == {*CASES, "narrow"}
            and set(data["timed"]) == set(CASES), "wrong suite")
    for name in (*CASES, "narrow"):
        case = fixture(name)
        require(encoded(data["inputs"][name]) == encoded(inputs(case)), "inputs changed")
        expected = {label: fingerprints(sequence(case, engine, controls=True))
                    for label, engine in engines(name)}
        require(data["controls"][name] == expected, "wrong control reply")
        if name in CASES:
            require(data["timed"][name] == fingerprints(sequence(case)), "wrong timed manifest")


def verify_samples(data):
    require(set(data["intervals"]) == set(map(str, CPUS)), "missing window")
    end = 0
    for cpu in CPUS:
        interval = data["intervals"][str(cpu)]
        require(end <= interval["start_ns"] < interval["end_ns"], "window order")
        end = interval["end_ns"]
    require({f"{cpu}.{i}" for cpu, i, _, _ in schedule()} == set(data["loads"]) and
            all(len(load) == 3 and all(type(v) in (float, int) and isfinite(v) and v >= 0
                                     for v in load) for load in data["loads"].values()), "load")
    for row, expected in zip(data["samples"], schedule(), strict=True):
        require((row["cpu"], row["round"], row["case"], row["label"]) == expected,
                "changed sample or order")
        timings = row["timings"]
        require(set(timings) == set(KEYS), "missing phase")
        peak = 0
        for key in KEYS:
            values = timings[key]
            metrics = ("wall", "first", "tail", "cpu", "wait", "peak_kib")
            require(set(values) == {*metrics, "response"} and
                    all(type(values[k]) is int and values[k] >= 0 for k in metrics)
                    and values["wall"] == values["first"] + values["tail"] > 0
                    and (key not in LONG or values["cpu"] > 0)
                    and values["peak_kib"] >= peak and values["peak_kib"] > 0,
                    "invalid timing or cumulative peak")
            peak = values["peak_kib"]
            require(values["response"] == data["timed"][row["case"]][key][1],
                    "reply differs from independent reconstruction")


def guard(values):
    limit = max(values["base"], values["repeat"])
    return dict(change_pct=100*(values["fast"]-limit)/limit,
                risk=100*values["fast"] > 105*limit)


def summarize(group):
    by_label = {k: [row["timings"] for row in group if row["label"] == k] for k in LABELS}

    def values(key, metric):
        return {k: [row[key][metric] for row in rows] for k, rows in by_label.items()}

    result = {}
    for key in KEYS:
        wall = values(key, "wall")
        sizes = {k: max(series) for k, series in values(key, "peak_kib").items()}
        stats = {k: distribution(series) for k, series in wall.items()}
        record = result[key] = dict(wall_ns=stats, peak_kib=sizes, peak=guard(sizes),
                                    tail=guard({k: v["p95"] for k, v in stats.items()}))
        if key in LONG:
            record.update(wall=trial(wall), cpu=trial(values(key, "cpu")))
    return result


def decide(windows):
    slow, risks = [], []
    for cpu, cases in windows.items():
        for name, timings in cases.items():
            for key in KEYS:
                for guard_name in ("tail", "peak"):
                    if timings[key][guard_name]["risk"]:
                        risks.append([cpu, name, key, guard_name])
                if key in LONG:
                    for metric in ("wall", "cpu"):
                        if not timings[key][metric]["faster"]:
                            slow.append([cpu, name, key, metric])
    return dict(long_not_confirmed=slow, risks=risks, trial_pass=not (slow or risks))


def audit(data, *, expected_tools=TOOLS):
    verify_controls(data, expected_tools=expected_tools)
    verify_samples(data)
    rows = data["samples"]
    windows, environment = {}, {}
    for cpu in CPUS:
        loads = [v[0] for k, v in data["loads"].items() if k.startswith(f"{cpu}.")]
        requests = [row["timings"][key] for row in rows if row["cpu"] == cpu for key in LONG]
        waits = [100*t["wait"]/t["wall"] for t in requests]
        environment[str(cpu)] = dict(load1=dict(**distribution(loads), maximum=max(loads)),
                                     wait_pct=dict(**distribution(waits), maximum=max(waits)))
        windows[str(cpu)] = {
            case: summarize([row for row in rows if row["case"] == case and row["cpu"] == cpu])
            for case in CASES}
    return dict(decision=decide(windows), windows=windows, processes=len(rows),
                timed_requests=len(rows)*len(KEYS), environment=environment,
                matched_observations=sum(2*LENGTHS[r["case"]] + 1024 + 6 for r in rows))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("samples", type=Path)
    print(encode(audit(read(cli.parse_args().samples))).decode(), end="")
