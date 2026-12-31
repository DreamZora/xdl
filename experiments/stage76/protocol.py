"""Check the external language, command, session, map and replay protocols."""
import json
import tomllib

from xumi_tools.catalog import STANDARD, select
from xumi_tools.coverage import require
from xumi_tools.project import encoded
from . import ARGS, REQUEST, WIDTHS, fingerprint, lines, samples

FORMATS = ("sv", "v", "rtlil", "gates")
EMITS = (*FORMATS, "signature", "timing", "ir", "netmap", "source-graph")


def catalog(t):
    keys = tomllib.loads(STANDARD.read_text())["libraries"].keys()
    mapping = {key: t.exe.parent / "stdlib" / (key.replace(".", "/") + ".xdl") for key in keys}
    signatures = {}
    with select(t.exe, mapping, []) as group:
        for member in sorted(group.public):
            result = group.signature(member)
            sig = result["signature"]
            sig["source"] = str(group.graph[sig["source"]].path.relative_to(t.exe.parent))
            signatures[member] = result
    default = signatures["std.flow.XStored"]["signature"]
    require(len(keys) == 14 and len(signatures) == 45 and default["parameters"] == {"W": 8}
            and default["outputs"]["data_out"]["width"] == 8, "unexpected standard catalog")
    (t.out / "catalog.json").write_bytes(encoded(signatures))
    return {key: fingerprint(value) for key, value in signatures.items()}


def row_trace(width):
    return [dict(sample=i, before=s.get("before"), after=s["expect"])
            for i, s in enumerate(samples(width), 1)]


def simulation(t, events):
    requests, traces = [], {}
    for w in WIDTHS:
        path = f"w{w}.jsonl"
        trace = row_trace(w)
        trace.append(dict(status="ok", engine="interpreter", checked=len(trace), samples=len(trace)))
        actual = t.run(f"sim-{w}", *ARGS, "-P", f"W={w}", "--sim", path)
        require([json.loads(s) for s in actual.splitlines()] == trace, f"CLI samples W={w}")
        traces[w] = trace
        requests.append(dict(REQUEST, params={"W": w}, sim=path, emit=["signature"]))
    raw = t.run("widths", "--session-v1", stdin=lines(requests))
    for w, reply in zip(WIDTHS, raw.splitlines(), strict=True):
        doc = json.loads(reply)
        sig = doc["artifacts"]["signature"]
        require(doc["ok"] and doc["trace"] == traces[w] and sig["parameters"] == {"W": w}
                and sig["inputs"]["data"]["width"] == sig["outputs"]["payload"]["width"] == w,
                f"session samples W={w}")
    reference = [dict(event=i, after=v["expect"]) for i, v in enumerate(events, 1)]
    reference.append(dict(status="ok", engine="interpreter", checked=len(events), events=len(events)))
    actual = t.run("events", *ARGS, "--events", "events.jsonl")
    require([json.loads(s) for s in actual.splitlines()] == reference, "event trace")
    doc = json.loads(t.run("event-v1", "--session-v1", stdin=lines([dict(REQUEST, events="events.jsonl")])))
    require(doc["ok"] and doc["trace"] == reference, "session event trace")
    return dict(widths=len(WIDTHS), samples=sum(len(v) - 1 for v in traces.values()), events=len(events),
                implicit=fingerprint(traces), explicit=fingerprint(reference), session=fingerprint(raw))


def artifacts(t, project):
    request = dict(REQUEST, emit=EMITS, sim="w8.jsonl")
    bad = dict(request, params={"W": 0})
    session = t.run("edit", "--session-v1", stdin=lines([request, request, bad, request]), code=1)
    first, warm, rejected, restored = map(json.loads, session.splitlines())
    for doc in (first, warm, restored):
        require(doc["version"] == 1 and doc["ok"] and doc["artifacts"] == first["artifacts"]
                and doc["trace"] == first["trace"], "edit not restored")
    require(warm["plan_reused"] and not warm["rebuilt"] and len(warm["reused"]) == 3, "cold repeat")
    require(not rejected["ok"] and rejected["diagnostic"]["code"] == "E_PARAM", "wrong parameter failure")
    t.run("invalid", *ARGS, "-P", "W=0", "--emit", "signature", code=1, error="E_PARAM:")
    verify = []
    for name in EMITS:
        raw = t.run(name, *(ARGS[:-2] if name == "source-graph" else ARGS), "--emit", name)
        value = raw if name in FORMATS else json.loads(raw)
        require(value == first["artifacts"][name], f"session/CLI: {name}")
        if name in project:
            require(value == project[name], f"project/CLI: {name}")
        if name in FORMATS:
            verify.extend(["--verify-" + name, t.logs / name / "stdout"])
    checked = json.loads(t.run("verify", *ARGS, "--verify-map", t.logs / "netmap/stdout", *verify))
    require(checked["ok"] and set(checked["verified"]) == {"map", *FORMATS}, checked)
    mapped = first["artifacts"]["netmap"]["definitions"]
    queue = mapped["Slot"]["instances"]["queue"]
    require(queue["source"]["line"] == 10 and queue["definition"] == "std$flow$$XStored$W$8"
            and all(queue[k]["name"] == "queue" for k in FORMATS), "incorrect instance mapping")
    for kind in ("sv", "v"):
        line = first["artifacts"][kind].splitlines()[queue[kind]["line"] - 1]
        require("queue(" in line and "// xdl:10:14" in line, "wrong RTL provenance")
    return dict(session=fingerprint(session), parameter=rejected["diagnostic"]["code"],
                outputs={k: fingerprint(v) for k, v in first["artifacts"].items()})


def capture(t, version):
    trace = row_trace(8)
    request = dict(REQUEST, sim="bad.jsonl", capture=True, seed=76)
    cli = t.run("fail", *ARGS, "--sim", "bad.jsonl", code=1,
                error="E_MISMATCH: sample 3 phase=after signal=payload")
    reply = json.loads(t.run("capture", "--session-v1", stdin=lines([request]), code=1))
    event = reply["diagnostic"]["event"]
    value = trace[2]["after"]["payload"]
    require(event == dict(index=3, kind="sample", phase="after", signal="payload", actual=value,
                          expected=value ^ 1, inputs=list(samples(8))[2]["inputs"])
            and [json.loads(line) for line in cli.splitlines()] == reply["trace"] == trace[:2],
            "wrong first difference")
    bundle = reply["bundle"]
    require(bundle["compiler"] == version and bundle["diagnostic"] == reply["diagnostic"]
            and bundle["request"] == request, "incorrect bundle")
    return bundle


def replay(t, file, current, label):
    history = json.loads(file.read_bytes())
    require(dict(history, compiler=current["compiler"]) == current, "changed embedded failure")
    same = history["compiler"] == current["compiler"]
    empty = t.out / "empty"
    empty.mkdir(exist_ok=True)
    for check in (False, True):
        args = ["--verify-files"] if check else []
        raw = t.run(f"{label}-{int(check)}", "--replay-bundle", file, *args,
                    cwd=t.app if check else empty, code=int(not same))
        doc = json.loads(raw)
        if same:
            require(doc["ok"] and doc["reproduced"] and doc["diagnostic"] == history["diagnostic"],
                    "original failure not reproduced")
        else:
            require(not doc["ok"] and doc["diagnostic"]["code"] == "E_BUNDLE"
                    and "incompatible" in doc["diagnostic"]["message"], "cross-version silent acceptance")
    require(not any(empty.iterdir()), "replay wrote into empty directory")
    return "reproduced" if same else "E_BUNDLE"
