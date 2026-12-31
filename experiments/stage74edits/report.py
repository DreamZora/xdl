"""Audit the paired schedule and reduce retained nanoseconds without rerunning XDL."""
from collections import defaultdict
from datetime import datetime
import gzip
import json
from math import ceil
import re
from statistics import median

from xumi_tools.coverage import require
from xumi_tools.project import digest, encoded
from . import FORMAL, STEPS, VERSIONS, fixture, inputs, schedule, sha, validate, wire


def distribution(values):
    values = sorted(values)
    center = median(values)
    return dict(p50=center, p95=values[ceil(len(values)*0.95)-1],
                mad=median(abs(v-center) for v in values))


def pair(rows, rounds):
    groups = {v: [r for r in rows if r["version"] == v] for v in VERSIONS}
    result = {"pairs": rounds}
    for v, series in groups.items():
        require([r["round"] for r in series] == list(range(1, rounds+1)), "incomplete pairing")
        result[v] = {key: distribution(r[key] for r in series)
                     for key in ("save_ns", "response_ns", "checked_ns")}
        result[v]["request_to_reply_ns"] = distribution(r["response_ns"]-r["save_ns"] for r in series)
        result[v]["validation_ns"] = distribution(r["checked_ns"]-r["response_ns"] for r in series)
        result[v]["peak_kib"] = max(r["peak_kib"] for r in series)
    for metric in ("response_ns", "checked_ns"):
        ratios = [b[metric]/a[metric] for a, b in zip(*groups.values(), strict=True)]
        old, new = [result[v][metric] for v in VERSIONS]
        band = max(0.05, 3*old["mad"]/old["p50"])
        result[metric] = dict(paired_median_ratio=round(median(ratios), 6),
                              paired_median_abs_change=round(median(abs(r-1) for r in ratios), 6),
                              candidate_slower=sum(r > 1 for r in ratios),
                              tail_ratio=round(new["p95"]/old["p95"], 6),
                              review_threshold=round(1+band, 6),
                              review=new["p95"] > old["p95"]*(1+band))
    return result


def summarize(data):
    rounds = data["rounds"]
    require(data["format"] == "xdl-v1-edits-1" and type(rounds) is int and 1 <= rounds <= FORMAL,
            "wrong edit run format or length")
    require(data["inputs"] == inputs(), "changed workload")
    host = data["host"]
    require(type(host["cpu"]) is int and host["cpu"] >= 0 and host["model"] and host["kernel"]
            and datetime.fromisoformat(host["start"]) < datetime.fromisoformat(host["end"]),
            "invalid host identity or capture time")
    require(data["compilers"].keys() == set(VERSIONS)
            and all(re.fullmatch("[0-9a-f]{64}", value) for value in data["compilers"].values()),
            "invalid compiler identity")
    workload = list(schedule(rounds))
    require(len(workload) == len(data["rows"]), "missing measurements")
    _, edits, requests = fixture()
    seen, counters, snapshots = {}, defaultdict(int), defaultdict(list)
    windows, repairs = defaultdict(list), defaultdict(int)
    rows = defaultdict(list)
    reusable, checked = {}, {}
    for spec, row in zip(workload, data["rows"], strict=True):
        i, step, version, mode = spec
        require(spec == tuple(row[k] for k in ("round", "step", "version", "mode")), "wrong round order")
        require(all(type(row[k]) is int and row[k] > 0 for k in
                    ("response_ns", "checked_ns", "request_bytes", "response_bytes", "rss_kib", "peak_kib"))
                and type(row["save_ns"]) is int and 0 <= row["save_ns"] < row["response_ns"] <= row["checked_ns"]
                and row["rss_kib"] <= row["peak_kib"] and (row["save_ns"] > 0) == (step in edits)
                and row["request_bytes"] == len(requests[step]), "invalid measurement")
        key = row["response"]
        require(key in data["replies"], "missing reply")
        raw = data["replies"][key].encode()
        require(len(raw) == row["response_bytes"] and sha(raw) == key, "wrong response bytes")
        if (key, step, mode) not in checked:
            reply = validate(raw, step, mode)
            fields = ("rebuilt", "reused", "plan_reused", "timing_rebound")
            cache = {k: reply.pop(k) for k in fields if k in reply}
            label = step if step in ("image", "width", "budget", "leaf", "error") else "initial"
            require(seen.setdefault(label, wire(reply)) == wire(reply), "cold, hot or cross-version mismatch")
            record = dict(cache=cache, sha256=key, size=len(raw))
            require(reusable.setdefault(f"{step}.{mode}", record) == record, "non-deterministic reply")
            checked[key, step, mode] = cache
        if mode == "hot":
            cache = checked[key, step, mode]
            counters[version] += len(cache.get("rebuilt", []))
            repairs[version] += int(step == "repair")
            window = windows[version]
            window.append(row["checked_ns"])
            index = 0 if step == "initial" else (i-1)*len(STEPS)+STEPS.index(step)+1
            if index % 100 == 0 or index == rounds*len(STEPS):
                snapshots[version].append(dict(edit=index, rss_kib=row["rss_kib"],
                                               peak_kib=row["peak_kib"], rebuilt=counters[version],
                                               recovered=repairs[version], samples=len(window),
                                               checked_ns=distribution(window)))
                window.clear()
        if step != "initial":
            rows[f"{step}.{mode}"].append(row)
    require(data["replies"].keys() == {k for k, _, _ in checked}, "unused response evidence")
    require(len(set(seen.values())) == len(seen) == 6, "unobservable edit")
    return dict(compilers=data["compilers"], host=data["host"], inputs=data["inputs"], feedback=reusable,
                rounds=rounds, edits=rounds*len(STEPS), complete=rounds == FORMAL,
                measurements=len(workload), checkpoints=dict(snapshots),
                cases={k: pair(v, rounds) for k, v in rows.items()})


def write(root, data):
    summary = summarize(data)
    path = root/"samples.json.gz"
    path.write_bytes(gzip.compress(wire(data), mtime=0))
    summary.update(samples_sha256=digest(path))
    (root/"summary.json").write_bytes(encoded(summary))
    return summary


def check(root):
    path = root/"samples.json.gz"
    summary = json.loads((root/"summary.json").read_bytes())
    require(summary["samples_sha256"] == digest(path), "changed samples")
    regenerated = summarize(json.loads(gzip.decompress(path.read_bytes())))
    regenerated.update(samples_sha256=digest(path))
    require(wire(summary) == wire(regenerated), "stale edit summary")
    return regenerated
