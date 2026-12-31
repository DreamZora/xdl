"""Audit each resident reply, check exclusive drop clocks and recompute all steps."""
from datetime import datetime
import gzip
import json
from statistics import median

from xumi_tools.coverage import require
from ..stage74edits.report import distribution
from ..stage86edits import Design, FORMAL, RC2, STEPS, SYSTEMS, sha
from ..stage86edits.report import artifacts
from ..stage86phases import COMMIT, LABELS, ordered
from . import GROUPS, HERE, PHASES


def counts(name, step):
    """Only summaries newly calculated inside the top check use the cone clocks."""
    initial = step == "initial"
    change = step.removesuffix("_back")
    rebuilt = {"leaf": 3, "port": 1, "image": 2}.get(change, 0)
    active = int(initial or rebuilt > 0)
    want = dict(request=1, read=2, select=1, aliases=1, index=1, propagate=int(not initial),
                walk=1+active, reply=1)
    if step != "error":
        want.update(timing=1, publish=1+int(not initial)+active, render=1,
                    retire=int(not initial)+rebuilt, drop_def=rebuilt+int(rebuilt > 0),
                    drop_plan=int(rebuilt > 0))
        if active:
            # Descendant checks can populate the same table before the top check.
            # PipeCore32 checks six children first, including Imm32 on leaf edits.
            total = {"r6c": 13, "n4b": 31}[name]
            if initial:
                cached, new = 0, {"r6c": 7, "n4b": 19}[name]
            elif change == "leaf" and name == "r6c":
                cached, new = 6, 1
            else:
                cached, new = total-(rebuilt-1), rebuilt-1
            want.update(top_finish=1, top_scan=1+cached+new, cached_cones=cached, new_cones=new,
                        top_graph=1, top_cycle=1, drop_cones=1, limits=1, layouts=1, inline=1, schedule=1)
        if step not in ("check", "sources"):
            want.update(expand=1+active, program=1, state=2, decode=7, compare=6, step=6, encode=6, reply=2)
    return [want.get(p, 0) for p in PHASES]


def phases(name, row):
    ready, first, end, nanos, calls = row["trace"]
    saved = row["start_ns"] + row["save_ns"]
    received = row["start_ns"] + row["response_ns"]
    measured = row["trace_received_ns"]
    require(all(type(t) is int and t >= 0 for t in (ready, first, end, *nanos, *calls, measured)),
            "bad clock")
    require(ready < first < end <= measured and saved < first < received <= measured and
            measured <= row["start_ns"] + row["checked_ns"] and sum(nanos) == end-first,
            "bad interval")
    require(calls == counts(name, row["step"]) and
            [n > 0 for n in nanos] == [bool(n) for n in calls], "wrong coverage")
    detail = dict(zip(PHASES, nanos, strict=True))
    groups = {k: sum(detail[p] for p in fields) for k, fields in GROUPS.items()}
    after_read = max(0, end-received)
    require(after_read <= detail["reply"], "inconsistent flush")
    return dict(**detail, **groups, service=end-first, after_read=after_read)


def validate(name, system, baseline, rounds):
    design = Design(name)
    require(system["manifest"] == baseline["manifest"] == design.manifest() and
            system["outputs"] == dict.fromkeys(LABELS, baseline["outputs"]), "wrong snapshot")
    artifacts(design, baseline["outputs"])
    expected = {r["step"]: r["response"] for r in baseline["rows"] if r["mode"] == "hot"}
    replies = system["replies"]
    require(replies == {h: baseline["replies"][h] for h in expected.values()} and
            all(sha(v.encode()) == h for h, v in replies.items()), "altered bytes")
    for step, key in expected.items():
        reply = design.validate(replies[key].encode(), step, "hot")
        if step == "error":
            require(reply["diagnostic"] == baseline["outputs"]["error"], "incorrect diagnosis")
    schedule = [(i, step, label) for i, step, mode, labels in ordered(rounds)
                if mode == "hot" for label in labels]
    rows = system["rows"]
    require(len(rows) == len(schedule), "missing step")
    pids = {}
    last = 0
    ready = None
    for r, spec in zip(rows, schedule, strict=True):
        _, step, label = spec
        require((r["round"], r["step"], r["label"]) == spec, "changed order")
        require(r["response"] == expected[step], "unexpected reply")
        require(all(type(r[k]) is int and r[k] >= 0 for k in
                    ("pid", "start_ns", "save_ns", "spawn_ns", "response_ns", "checked_ns",
                     "cpu_ns", "wait_ns", "peak_kib", "rss_kib")) and
                r["start_ns"] > last and r["spawn_ns"] == 0 and
                (r["save_ns"] > 0) == (step in design.edits) and
                r["checked_ns"] > r["response_ns"] > r["save_ns"] and
                r["peak_kib"] >= r["rss_kib"] > 0, "invalid sample")
        last = r["start_ns"] + r["checked_ns"]
        require(r["pid"] > 0 and pids.setdefault(label, r["pid"]) == r["pid"] and
                len(set(pids.values())) == len(pids), "mixed or restarted sessions")
        if label == "probe":
            phases(name, r)
            if ready is None:
                ready = r["trace"][0]
            require(ready == r["trace"][0], "different start time")
        else:
            require("trace" not in r and "trace_received_ns" not in r, "instrumented control")


def reduce_step(name, step, rows):
    by_label = {k: [r for r in rows if r["label"] == k] for k in LABELS}
    details = [phases(name, r) for r in by_label["probe"]]
    metrics = {
        k: dict(peak_kib=max(r["peak_kib"] for r in series),
                **{v: distribution(r[v] for r in series)
                   for v in ("response_ns", "checked_ns", "cpu_ns", "wait_ns")})
        for k, series in by_label.items()
    }

    def change(label, absolute=False):
        changes = [100*(b["response_ns"]/a["response_ns"]-1)
                   for a, b in zip(by_label["rc2"], by_label[label], strict=True)]
        return round(median(map(abs, changes) if absolute else changes), 3)

    def share(part, whole):
        if details[0][whole] == 0:
            return None
        return round(median(100*d[part]/d[whole] for d in details), 2)

    return dict(metrics=metrics, probe_pct=change("probe"), noise_pct=change("repeat", True),
                phases_ns={p: distribution(d[p] for d in details) for p in details[0]},
                calls=dict(zip(PHASES, counts(name, step), strict=True)),
                cached_of_check_pct=share("cached_cones", "connections"),
                cached_of_service_pct=share("cached_cones", "service"),
                plan_of_release_pct=share("drop_plan", "release"),
                inline_of_expansion_pct=share("inline", "expansion"))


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
    result = {}
    for name in SYSTEMS:
        current = data["systems"][name]
        validate(name, current, old["systems"][name], rounds)
        result[name] = {s: reduce_step(name, s, [r for r in current["rows"] if r["step"] == s])
                        for s in STEPS}
    return result
