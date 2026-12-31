"""Validate each interleaved process and rebuild distributions from the raw clocks."""
from datetime import datetime
import gzip
import json
from statistics import median

from xumi_tools.coverage import require
from ..stage74edits.report import distribution
from ..stage86edits import Design, FORMAL, RC2, STEPS, SYSTEMS
from ..stage86edits.report import audit
from . import COMMIT, GROUPS, HERE, LABELS, PHASES, ordered


def phases(row):
    ready, first, end, durations, calls = row["trace"]
    saved = row["start_ns"] + row["save_ns"]
    fresh = row["mode"] == "fresh"
    require(all(type(t) is int and t >= 0 for t in
                (ready, first, end, *durations, *calls, row["trace_received_ns"])), "bad clock")
    require((not fresh or saved < ready) and ready < first and
            saved + row["spawn_ns"] < first < row["start_ns"] + row["response_ns"] and
            first < end <= row["trace_received_ns"] and sum(durations) == end-first,
            "bad phase interval")
    want = dict(request=1, read=2, select=1, aliases=1, index=1, walk=1, reply=1)
    if row["step"] != "error":
        want.update(timing=1, publish=1, render=1)
        if row["step"] not in ("check", "sources"):
            # Six rows plus the EOF check. State setup straddles program lookup.
            want.update(expand=1, program=1, state=2, decode=7, compare=6, step=6, encode=6, reply=2)
    require(calls == [want.get(k, 0) for k in PHASES] and
            [n > 0 for n in durations] == [bool(n) for n in calls], "unexpected phase coverage")
    detail = dict(zip(PHASES, durations, strict=True))
    groups = {k: sum(detail[p] for p in fields) for k, fields in GROUPS.items()}
    require(sum(groups.values()) == end-first, "overlapping groups")
    received = row["start_ns"] + row["response_ns"]
    after_read = max(0, end-received)
    require(after_read <= detail["reply"], "flush predates reply")
    return dict(**detail, **groups, service=end-first, startup=ready-saved if fresh else 0,
                after_read=after_read, after_flush=max(0, received-end),
                receive=first-(ready if fresh else saved))


def validate_order(rows, rounds, expected):
    schedule = [(i, step, mode, label) for i, step, mode, labels in ordered(rounds) for label in labels]
    require(len(rows) == len(schedule), "missing response")
    owners = {}
    hot = None
    last = 0
    for r, spec in zip(rows, schedule, strict=True):
        require((r["round"], r["step"], r["mode"], r["label"]) == spec, "bad order")
        _, step, mode, label = spec
        require(r["response"] == expected[step, mode], "changed RC2 bytes")
        require(type(r["pid"]) is int and r["pid"] > 0 and
                owners.setdefault(r["pid"], label) == label, "mixed PIDs")
        require(type(r["start_ns"]) is int and last < r["start_ns"], "overlapping requests")
        last = r["start_ns"] + r["checked_ns"]
        if label == "probe":
            require("trace" in r and "trace_received_ns" in r and
                    r["start_ns"] + r["response_ns"] <= r["trace_received_ns"] <= last,
                    "missing instrumented trace")
            phases(r)
            if mode == "hot":
                hot = hot or r["trace"][0]
                require(r["trace"][0] == hot, "changed V1 session")
        else:
            require("trace" not in r and "trace_received_ns" not in r, "instrumented control")


def composition(probe):
    # Derive the share inside each trace before reducing across rounds.
    fields = {k: (k,) for k in GROUPS}
    fields.update(walk=("walk",), build_model=("build", "model"))
    shares = {k: round(median(100*sum(p[v] for v in keys)/p["service"] for p in probe), 2)
              for k, keys in fields.items()}
    return dict(median_pct=shares, build_above_model=sum(p["build"] > p["model"] for p in probe),
                walk_above_model=sum(p["walk"] > p["model"] for p in probe))


def reduce_system(system, baseline, design, rounds):
    rows = system["rows"]
    require(system["manifest"] == baseline["manifest"] and
            system["replies"] == baseline["replies"] and
            system["outputs"] == dict.fromkeys(LABELS, baseline["outputs"]), "86a snapshot mismatch")
    expected = {(r["step"], r["mode"]): r["response"] for r in baseline["rows"]}
    validate_order(rows, rounds, expected)
    summaries = {}
    for label in LABELS:
        series = [r for r in rows if r["label"] == label]
        summaries[label] = audit(design, dict(system, outputs=system["outputs"][label], rows=series), rounds)
    result = {}
    for step in STEPS:
        result[step] = {}
        for mode in ("hot", "fresh"):
            group = [r for r in rows if r["step"] == step and r["mode"] == mode]
            by_label = {label: [r for r in group if r["label"] == label] for label in LABELS}
            probe = [phases(r) for r in by_label["probe"]]

            def ratio(label, absolute=False):
                values = [100*(b["response_ns"]/a["response_ns"]-1)
                          for a, b in zip(by_label["rc2"], by_label[label], strict=True)]
                return round(median(map(abs, values) if absolute else values), 3)

            result[step][mode] = dict(
                metrics={label: summaries[label][step][mode] for label in LABELS},
                phases_ns={k: distribution(p[k] for p in probe) for k in probe[0]},
                composition=composition(probe),
                probe_pct=ratio("probe"), repeat_pct=ratio("repeat"), noise_pct=ratio("repeat", True))
    return result


def summarize(data, rounds=FORMAL):
    info = json.loads((HERE / "probe.json").read_text())
    require(info["commit"] == COMMIT and data["probe"] == info and
            data["compilers"] == dict(rc2=RC2, repeat=RC2, probe=info["compiler"]), "wrong program")
    require(type(data["rounds"]) is int and data["rounds"] == rounds and 1 <= rounds <= FORMAL,
            "wrong sample count")
    host = data["host"]
    require(host["cpu"] >= 0 and host["kernel"] and host["python"] and host["model"] and
            datetime.fromisoformat(host["start"]) < datetime.fromisoformat(host["end"]) and
            all(len(host[k]) == 3 and min(host[k]) >= 0 for k in ("load_start", "load_end")), "bad host")
    require(set(data["systems"]) == set(SYSTEMS), "missing system")
    old = json.loads(gzip.decompress((HERE.parent / "stage86edits/rc2/samples.json.gz").read_bytes()))
    require(old["compiler"] == RC2, "changed reference")
    return {k: reduce_system(data["systems"][k], old["systems"][k], Design(k), rounds) for k in SYSTEMS}
