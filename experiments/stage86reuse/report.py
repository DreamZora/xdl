"""Reconstruct all decisions from the original RC2 replies and paired clocks."""
from datetime import datetime
import gzip
import json
from math import exp, log, sqrt
from statistics import median

from xumi_tools.coverage import require
from xumi_tools.project import digest
from ..stage74edits.report import distribution
from ..stage86edits import RC2, STEPS, SYSTEMS, Design, sha
from ..stage86phases import COMMIT
from . import CPUS, EDITS, HERE, LABELS, PATCH, ROUNDS, schedule

FIELDS = ("save_ns", "response_ns", "checked_ns", "cpu_ns", "wait_ns", "peak_kib", "rss_kib")


def contrast(group, metric):
    a, r, b = ([row[metric] for row in group[k]] for k in LABELS)
    if min(*a, *r, *b) <= 0:
        return dict(status="no_resolution")
    pairs = list(zip(a, r, b, strict=True))
    noise = exp(median(abs(log(x/y)) for x, y, _ in pairs))
    ratio = median(z/sqrt(x*y) for x, y, z in pairs)
    ba = median(z/x for x, _, z in pairs)
    br = median(z/y for _, y, z in pairs)
    threshold = max(1.05, noise)
    if noise > 1.10:
        status = "uncertain"
    elif ratio < 1/threshold and max(ba, br) < 1:
        status = "faster"
    elif ratio > threshold:
        status = "slower"
    else:
        status = "unproven"
    return dict(status=status, ratio=ratio, noise=noise, ba=ba, br=br)


def reduce_step(rows):
    group = {k: [row for row in rows if row["label"] == k] for k in LABELS}
    dist = {k: {field: distribution(row[field] for row in series) for field in FIELDS}
            for k, series in group.items()}
    a, r, b = (dist[k]["checked_ns"]["p95"] for k in LABELS)
    return dict(by_label=dist, wall=contrast(group, "checked_ns"), cpu=contrast(group, "cpu_ns"),
                tail_risk=10*b > 11*max(a, r))


def audit(data, baseline, design, cpu):
    require(data["grouping"] == dict.fromkeys(LABELS, dict(private_core=True, affinity=[cpu])),
            "wrong scheduling group")
    require(data["manifest"] == design.manifest() == baseline["manifest"], "input changed")
    require(data["outputs"] == dict.fromkeys(LABELS, baseline["outputs"]["rc2"]), "CLI or cold mismatch")
    expected = {r["step"]: r["response"] for r in baseline["rows"]
                if r["label"] == "rc2" and r["mode"] == "hot"}
    require(set(data["replies"]) == set(expected.values()), "missing replies")
    for step, code in expected.items():
        raw = data["replies"][code].encode()
        require(sha(raw) == code, "reply damaged")
        design.validate(raw, step, "hot")
    rows = data["rows"]
    require(len(rows) == 3*(1+ROUNDS*len(STEPS)), "missing step")
    pids, last = {}, 0
    order = ((i, s, k) for i, s, labels in schedule(cpu) for k in labels)
    for row, spec in zip(rows, order, strict=True):
        _, step, label = spec
        require((row["round"], row["step"], row["label"]) == spec, "wrong order")
        require(row["response"] == expected[step], "changed behavior")
        pid = row["pid"]
        require(type(pid) is int and pid > 0 and pids.setdefault(label, pid) == pid, "restarted")
        require(all(type(row[k]) is int and row[k] >= 0 for k in (*FIELDS, "start_ns", "spawn_ns"))
                and row["start_ns"] > last and not row["spawn_ns"]
                and row["checked_ns"] > row["response_ns"] > row["save_ns"]
                and bool(row["save_ns"]) == (step in design.edits)
                and row["peak_kib"] >= row["rss_kib"] > 0, "invalid clock or memory")
        last = row["start_ns"] + row["checked_ns"]
    require(len(set(pids.values())) == 3, "shared PID")
    peak = {k: max(r["peak_kib"] for r in rows if r["label"] == k) for k in LABELS}
    steps = {s: reduce_step([r for r in rows if r["step"] == s]) for s in STEPS}
    tail = [s for s in STEPS if steps[s]["tail_risk"]]
    gain = [s for s in EDITS if steps[s]["wall"]["status"] == "faster"]
    risk = 10*peak["B"] > 11*max(peak["A"], peak["R"])
    return dict(steps=steps, peak=peak, tail=tail, gains=gain, peak_risk=risk,
                passed=not tail and not risk and len(gain) == len(EDITS))


def summarize(windows, patch=PATCH):
    info = json.loads(patch.with_name("build.json").read_bytes())
    require(info["patch"] == digest(patch) and info["commit"] == COMMIT, "wrong source or reference")
    return summarize_programs(windows, info, info["compiler"])


def summarize_programs(windows, info, compiler):
    old = HERE.parent / "stage86phases/first/samples.json.gz"
    reference = json.loads(gzip.decompress(old.read_bytes()))
    require(reference["compilers"]["rc2"] == RC2, "wrong source or reference")
    results = []
    designs = {name: Design(name) for name in SYSTEMS}
    end = None
    for cpu, window in zip(CPUS, windows, strict=True):
        host = window["host"]
        start = datetime.fromisoformat(host["start"])
        require((end is None or start > end) and host["cpu"] == cpu and
                host["kernel"] and host["model"] and host["python"] and
                all(len(host[k]) == 3 and min(host[k]) >= 0 for k in ("load_start", "load_end")),
                "wrong measurement window")
        end = datetime.fromisoformat(host["end"])
        require(end > start and window["build"] == info and window["programs"] ==
                dict(A=RC2, R=RC2, B=compiler) and set(window["systems"]) == set(SYSTEMS),
                "wrong binary or systems")
        systems = {n: audit(window["systems"][n], reference["systems"][n], designs[n], cpu)
                   for n in SYSTEMS}
        results.append(dict(host=host, systems=systems))
    return dict(windows=results, passed=all(s["passed"] for w in results for s in w["systems"].values()))
