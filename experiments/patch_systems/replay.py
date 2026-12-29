"""Pair the public CLI and one fresh seven-request V1 session on a full independent workload."""
import json
from pathlib import Path
import subprocess

from ..conv.edits.session import session
from ..stage7d.check_session import request
from ..stage7d.long_session import encode
from ..stage7d.measure import digest as file_digest
from ..stage72 import digest, require
from ..stage72scale.inventory import command
from ..stage74systems.__main__ import FAULTS, check

# N4b netmap alone exceeds the V1 test client's 64 MiB line bound.
SESSION = ("v", "sv", "rtlil", "ir", "map")
CLI = (*SESSION, "gates", "netmap")
STEPS = ("build", "first", "full", "short", "repeat", "fault", "repair")


def fingerprint(value):
    return digest(encode(value).encode())


def emit(exe, folder, project):
    result = {}
    for target in CLI:
        raw = subprocess.run([exe, *command(project), "--emit", target], cwd=folder,
                             capture_output=True, check=True, timeout=180)
        require(raw.stdout and not raw.stderr, "missing output or diagnostics on "+target)
        item = dict(bytes=len(raw.stdout), sha256=digest(raw.stdout))
        if target in ("ir", "map"):
            item["canonical"] = fingerprint(json.loads(raw.stdout))
        result[target] = item
        del raw
    return result


def same_artifacts(received, cli):
    require(set(received) == set(SESSION), "missing V1 artifact")
    for key, value in received.items():
        actual = fingerprint(value) if key in ("ir", "map") else digest(value.encode())
        require(actual == cli[key].get("canonical", cli[key]["sha256"]), "V1 differs from CLI "+key)


def stimulus(path, rows):
    with path.open("w") as out:
        for row in rows:
            print(json.dumps(row, separators=(",", ":")), file=out)


def observations(rows, events, failure=False):
    """Canonical JSON distinguishes false from zero and covers every output and sample number."""
    unit = "event" if events else "sample"
    trace = []
    for number, row in enumerate(rows, 1):
        entry = {unit: number, "after": row["expect"]}
        if not events:
            entry["before"] = row.get("before")
        trace.append(entry)
    if not failure:
        trace.append(dict(status="ok", checked=len(rows), engine="interpreter",
                          **{unit+"s": len(rows)}))
    return fingerprint(trace)


def inputs(name, rows, folder, events):
    index, signal = FAULTS[name]
    row = rows[index-1]
    changed = dict(row, expect=row["expect"].copy())
    changed["expect"][signal] ^= 1
    stimulus(folder/"full.jsonl", rows)
    stimulus(folder/"short.jsonl", rows[:2])
    stimulus(folder/"fault.jsonl", [*rows[:index-1], changed, rows[index]])
    failure = dict(index=index, kind="event" if events else "sample", phase="after", signal=signal,
                   inputs=row["inputs"], expected=changed["expect"][signal], actual=row["expect"][signal])
    traces = dict(short=observations(rows[:2], events), full=observations(rows, events),
                  fault=observations(rows[:index-1], events, failure=True))
    return failure, traces


def replay(name, project, exe):
    folder = Path(project["top"]).parent
    msg = dict(version=1, top=Path(project["top"]).name,
               libs=[Path(x).name for x in project["libs"]],
               images={k: Path(x).name for k, x in project["images"].items()})
    paths = [msg["top"], *msg["libs"], *msg["images"].values()]
    sources = {name: file_digest(folder/name) for name in paths}
    exports = emit(exe, folder, msg)
    cli = check(exe, name, project)
    events = project["events"]
    mode = "events" if events else "sim"
    failure, traces = inputs(name, project["rows"], folder, events)
    vectors = {case: file_digest(folder/(case+".jsonl")) for case in traces}
    require(vectors["full"] == cli["vectors"], "CLI and V1 inputs differ")
    records = {}
    with session(folder, exe, errors=True) as proc:
        for step in STEPS:
            case = {"first": "short", "short": "short", "fault": "fault"}.get(step, "full")
            query = msg.copy()
            if step != "build":
                query[mode] = case+".jsonl"
            if step in ("build", "repair"):
                query["emit"] = list(SESSION)
            if step == "fault":
                query["emit"] = ["sv"]
            reply = request(proc, query)
            if step != "build":
                trace = reply.pop("trace")
                require(fingerprint(trace) == traces[case], name+" "+step+" trace")
                del trace
                reply["trace_sha256"] = traces[case]
            else:
                require("trace" not in reply, "build returned a trace")
            if step == "fault":
                diag = reply["diagnostic"]
                require(reply["ok"] is False and "artifacts" not in reply
                        and diag["code"] == "E_MISMATCH" and encode(diag["event"]) == encode(failure)
                        and diag["primary"]["file"] == msg["top"]
                        and diag["secondary"]["file"] == "fault.jsonl"
                        and diag["secondary"]["line"] == failure["index"], "wrong first difference")
            else:
                require(reply["ok"] is True and "diagnostic" not in reply
                        and reply["plan_reused"] is (step not in ("build", "first"))
                        and reply["timing_rebound"] is (step == "build"), name+" "+step+" plan")
                artifacts = reply.pop("artifacts")
                if step in ("build", "repair"):
                    same_artifacts(artifacts, exports)
                    reply["artifact_sha256"] = fingerprint(artifacts)
                else:
                    require(artifacts == {}, "unexpected artifact")
                del artifacts
            records[step] = reply
    require(emit(exe, folder, msg) == exports, "post-repair CLI outputs differ")
    require({key: file_digest(folder/key) for key in paths} == sources, "project changed")
    return dict(project=msg, sources=sources, exports=exports, cli=cli,
                vectors=vectors, expected=traces, steps=records)
