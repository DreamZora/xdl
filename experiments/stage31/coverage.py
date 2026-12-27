"""Validate source discipline, conservation and exercised combinations before simulation."""
from collections import Counter
from hashlib import sha256
import itertools
import json

from . import INPUTS, OUTPUTS
from .reference import Reference


def encoded(rows):
    return "".join(json.dumps(e, sort_keys=True, separators=(",", ":"))+"\n" for e in rows)


def check(rows):
    model = Reference()
    held_sample = held_query = None
    collisions = set()
    for i, row in enumerate(rows):
        p, q = row["inputs"], row["expect"]
        for values, widths in ((p, INPUTS), (q, OUTPUTS)):
            if values.keys() != widths.keys() or any(type(v) != int or v < 0 or v >= 1 << widths[k]
                                                      for k, v in values.items()):
                raise ValueError(f"event {i}: invalid port")
        sensor = p["sensor_clk"] and not model.prev["sensor_clk"]
        host = p["host_clk"] and not model.prev["host_clk"]
        ready, room = model.ready(p["take"])
        if not p["rst_n"]:
            held_sample = held_query = None
        else:
            sample = (p["slot"], p["lanes"], p["reading"]) if p["sample_valid"] else None
            query = p["query_slot"] if p["query"] else None
            if held_sample is not None and sample != held_sample:
                raise ValueError(f"event {i}: producer withdrew a blocked sample")
            if held_query is not None and query != held_query:
                raise ValueError(f"event {i}: host withdrew a blocked query")
            if sensor:
                held_sample = None if ready else sample
            if host:
                held_query = None if room else query
                if (room and query is not None and q["applied"] and query == q["updated_slot"]):
                    collisions.add((query, q["reply_lanes"], q["updated_lanes"]))
        if model.step(p) != q:
            raise ValueError(f"event {i}: reference drift")
    st = model.stats
    if (model.samples or model.pending or held_sample is not None or held_query is not None or
            st["accepted"] != st["applied"]+st["discarded"] or
            st["queries"] != st["replies"]+st["reply_cancelled"]):
        raise ValueError("incomplete drain or unaccounted transfer")
    return st, collisions


def review(cases):
    totals = Counter()
    report = {}
    for name, rows in cases.items():
        st, combos = check(rows)
        if name == "sweep" and combos != set(itertools.product(range(8), range(4), range(4))):
            raise ValueError(f"{name}: incomplete collision matrix")
        totals.update(st)
        report[name] = dict(events=len(rows), collisions=len(combos),
                            sha256=sha256(encoded(rows).encode()).hexdigest(), counts=dict(st))
    required = ("held_during_update", "replaced", "simultaneous_io", "blocked", "same_slot",
                "discarded", "reply_cancelled", "reset_stopped", "reset_on_update", "reset_full",
                "reset_during_release", "disabled")
    for key in required:
        if not totals[key]:
            raise ValueError(f"unexercised condition {key}")
    return dict(cases=report, events=sum(len(rows) for rows in cases.values()), totals=dict(totals))
