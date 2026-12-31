"""Reconstruct every scheduled reply, including failure, invalidation and repair."""
from datetime import datetime
import re

from xumi_tools.coverage import require
from ..stage74edits.report import distribution
from . import FORMAL, OUTPUTS, RC2, STEPS, SYSTEMS, Design, schedule, sha


def artifacts(design, outputs):
    require(set(outputs) == {"initial", *STEPS}, "missing output check")
    base = outputs["initial"]
    for step, values in outputs.items():
        if step == "error":
            continue
        require(set(values) == set(OUTPUTS) and
                all(re.fullmatch("[0-9a-f]{64}", v) for v in values.values()), "invalid outputs")
        changed = {"leaf": {"source-graph", "sv", "v"},
                   "image": {"sv", "v"}, "port": set(OUTPUTS)}
        require({k for k in values if values[k] != base[k]} == changed.get(step, set()),
                f"{design.name} wrong artifacts after {step}")
    for target in ("sv", "v"):
        require(len({outputs[k][target] for k in ("initial", "leaf", "image", "port")}) == 4,
                "mutations aliased in RTL")


def audit(design, system, rounds):
    require(design.manifest() == system["manifest"], "input changed")
    artifacts(design, system["outputs"])
    replies = system["replies"]
    rows = system["rows"]
    require(len(rows) == 1 + 2 * rounds * len(STEPS), "missing step")
    require(set(replies) == {r["response"] for r in rows} and
            all(sha(text.encode()) == key for key, text in replies.items()), "altered replies")
    fresh = {r["pid"] for r in rows if r["mode"] == "fresh"}
    require(len(fresh) == rounds * len(STEPS) and rows[0]["pid"] not in fresh,
            "expected one independent process per fresh request")
    snapshots = {}
    for (i, step, mode), row in zip(schedule(rounds), rows, strict=True):
        require((i, step, mode) == (row["round"], row["step"], row["mode"]), "out of order")
        for metric in ("save_ns", "spawn_ns", "response_ns", "checked_ns", "cpu_ns",
                       "wait_ns", "peak_kib", "rss_kib"):
            require(type(row[metric]) is int and row[metric] >= 0, "invalid measurement")
        require((row["save_ns"] > 0) == (step in design.edits) and
                (row["spawn_ns"] > 0) == (mode == "fresh") and
                row["checked_ns"] > row["response_ns"] > row["save_ns"] + row["spawn_ns"]
                and row["peak_kib"] >= row["rss_kib"] > 0, "bad sample")
        if mode == "hot":
            require(row["pid"] == rows[0]["pid"], "session restarted")
        raw = replies[row["response"]].encode()
        result = design.validate(raw, step, mode)
        key = step if step in ("leaf", "port", "image", "sources", "error", "check") else "base"
        require(snapshots.setdefault(key, result) == result, "unequal visible replies")
        if step == "error":
            require(result["diagnostic"] == system["outputs"]["error"], "different diagnosis")
    summary = {}
    for step in STEPS:
        summary[step] = {}
        for mode in ("fresh", "hot"):
            group = [r for r in rows if r["step"] == step and r["mode"] == mode]
            summary[step][mode] = {
                **{k: distribution(r[k] for r in group)
                   for k in ("spawn_ns", "response_ns", "checked_ns", "cpu_ns", "wait_ns")},
                "peak_kib": max(r["peak_kib"] for r in group)}
    return summary


def summarize(data, rounds=FORMAL):
    require(data["compiler"] == RC2 and data["rounds"] == rounds and 1 <= rounds <= FORMAL,
            "wrong build or sample count")
    host = data["host"]
    require(datetime.fromisoformat(host["start"]) < datetime.fromisoformat(host["end"])
            and host["model"] and host["kernel"] and host["python"] and host["cpu"] >= 0,
            "missing environment")
    require(set(data["systems"]) == set(SYSTEMS), "missing system")
    return {name: audit(Design(name), data["systems"][name], rounds) for name in SYSTEMS}
