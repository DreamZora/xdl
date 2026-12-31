"""Account for every launch/capture pair and cross-check the core independently."""
from collections import defaultdict
from decimal import Decimal
from hashlib import sha256
import re

from xumi_tools.project import digest, encoded
from xumi_tools.timing import LIBRARIES, require
from ..stage30c.measure import load
from ..stage35b.support import pairs
from ..stage40a.paths import SLOW
from ..stage41replay import verify
from . import BACKPRESSURE, RADICES

MODES = ("min", "max")


def inventory(record):
    meta = record["inputs"]
    names = {}
    for cell, rows in record["resources"]["aliases"].items():
        item, = rows
        names[cell] = item["signal"].removeprefix(meta["top"]+".")
    require(len(set(names.values())) == len(names) == record["resources"]["registers"], "E_REG", meta["top"])

    def label(pin):
        return names[pin.split("/")[0]] if "/" in pin else pin

    endpoints = [(label(a), label(b)) for a, b in record["physical"]]
    require(len(set(endpoints)) == len(endpoints) and BACKPRESSURE in endpoints, "E_SUPPORT", meta["top"])
    if meta["top"] == "Dispatch":
        lag = meta["lag"]
        core = {(a.removeprefix("core."), b.removeprefix("core.")) for a, b in endpoints if b.startswith("core.")}
        expected = {(a, b) for a, b in pairs(65, RADICES[lag], True)
                    if not b.startswith(("selected", "valid", "multiple"))}
        require(core == expected, "E_CORE", sorted(core ^ expected)[:5])
        for signal in ("cancel", "rst"):
            require((signal, "ready_in") in endpoints and (signal, "present") in endpoints,
                    "E_CONTROL", signal)
        for i in range(16):
            chain = [f"tag_in[{i}]"]+[f"meta{n}[{i}]" for n in range(lag+1)]
            chain.append(f"tag_out[{i}]")
            require(set(zip(chain, chain[1:])) <= set(endpoints), "E_TAG", i)
    return endpoints


def category(a, b):
    if (a, b) == BACKPRESSURE:
        return "backpressure"
    if a in ("rst", "cancel", "ready_out", "offer"):
        return a
    for role, prefixes in (("selector", ("core.",)), ("tag", ("tag", "meta", "seq")),
                           ("queue", ("q", "active")),
                           ("control", ("occupied", "inflight", "buffered", "present", "ready", "valid", "full")),
                           ("arithmetic", ("wide", "rounded", "limited", "mul.", "product", "addend"))):
        if b.startswith(prefixes):
            return role
    return "payload"


def point(rows):
    slack, a, b = min(rows)
    return dict(checks=len(rows), violations=sum(v < 0 for v, *_ in rows), start=a, end=b, ns=str(slack))


def table(work, record, logical, corner):
    path = work/corner
    report = load(path/"data.json")
    groups = defaultdict(list)
    all_rows = defaultdict(list)
    values = {}
    expected = len(logical)*2
    require(report["observed"] == report["expected"] == len(report["checks"]) == expected,
            "E_COVERAGE", path)
    for i, row in enumerate(report["checks"]):
        a, b = logical[i//2]
        mode = MODES[i%2]
        require([row["start"], row["end"]] == record["physical"][i//2] and row["mode"] == mode,
                "E_ENDPOINT", path)
        slack = Decimal(row["slack_ns"])
        groups[category(a, b), mode].append((slack, a, b))
        all_rows[mode].append((slack, a, b))
        values[a, b, mode] = slack
    lines = [f"{a}\t{b}\t{mode}\t{values[a,b,mode]}\n" for a, b, mode in sorted(values)]
    (path/"slack.tsv").write_text("".join(lines))
    summary = {m: point(all_rows[m]) for m in MODES}
    summary["groups"] = {name: {m: point(groups[name, m]) for m in MODES} for name, _ in groups}
    summary["sha256"] = digest(path/"slack.tsv")
    if corner == SLOW:
        worst = report["max"]["worst"]
        a, b = worst["start"], worst["end"]
        marker = f"CHECK {a} {b} max\nOBSERVED {a} {b}\n"
        text = (path/"sta.log").read_text().split(marker)
        require(len(text) == 2, "E_TRACE", path)
        hops = re.findall(r"^\s*([\d.-]+)\s+[\d.-]+ [v^] (\S+) \((sg13g2_\w+)\)$",
                          text[1].partition("\nCHECK ")[0], re.M)
        require(hops and worst["slack_ns"] == summary["max"]["ns"], "E_TRACE", path)
        start, end = logical[record["physical"].index([a, b])]
        summary["slow_setup"] = dict(start=start, end=end, cells=[list(r) for r in hops])
    return summary, values


def compare(old, new, mode):
    left, right = [{k: v for k, v in table.items() if k[2] == mode} for table in (old, new)]
    common = left.keys() & right.keys()
    changes = [(right[k]-left[k], k[0], k[1]) for k in common]
    added, removed = right.keys()-common, left.keys()-common
    return dict(added=len(added), removed=len(removed), common=len(common),
                added_bad=sum(right[k] < 0 for k in added), removed_bad=sum(left[k] < 0 for k in removed),
                improved=sum(d > 0 for d, *_ in changes), regressed=sum(d < 0 for d, *_ in changes),
                fixed=sum(left[k] < 0 <= right[k] for k in common),
                broken=sum(right[k] < 0 <= left[k] for k in common),
                worst_change=list(map(str, min(changes))))


def summarize(work):
    record = load(work/"inventory.json")
    endpoints = inventory(record)
    inputs = record["inputs"]
    for name, expected in inputs["sha256"].items():
        require(digest(work/name) == expected, "E_STALE", work/name)
    replay = load(work/"replay.json")
    if inputs["top"] == "Dispatch":
        verify(replay, inputs["lag"])
        files = replay["files"]
    else:
        files = replay["sha256"]
        require(replay["observed"] == 8753, "E_TRACE", work)
    require(files["mapped.v"] == inputs["sha256"]["mapped.v"], "E_STALE", work)
    views, values = {}, {}
    for corner in LIBRARIES:
        views[corner], values[corner] = table(work, record, endpoints, corner)
    result = dict(**inputs, pairs=len(endpoints), inventory=sha256(encoded(sorted(endpoints))).hexdigest(),
                  flops=record["resources"]["registers"], area=record["area"], replay=replay,
                  views=views, cut=load(work/"cut/data.json"))
    return result, values
