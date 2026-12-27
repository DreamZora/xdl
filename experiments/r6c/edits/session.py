"""Compare cold and warm V1 replies and check each delivered map independently."""
import json

from ...conv.edits.session import session
from ...r5.edits import fingerprint, sources
from ...r5.edits.checks import save, verify
from ...r6b.edits import check_span
from ...stage7a.runner import invoke, success
from ...stage7d.check_session import request
from ...stage7d.long_session import encode
from ...stage8b.system import IMAGES
from . import SHARED, TOP, artifacts


def samples(rows):
    return [dict(sample=i, before=b, after=a) for i, (_, a, b) in enumerate(rows, 1)]


def trace_hash(rows):
    trace = samples(rows)
    trace.append(dict(engine="interpreter", samples=len(rows), checked=len(rows), status="ok"))
    return fingerprint(encode(trace))


def diagnose(reply, case, files, fault):
    diag = reply["diagnostic"]
    info = {k: diag[k] for k in ("code", "instance", "primary", "secondary")}
    if reply["ok"] is not False or "artifacts" in reply:
        raise ValueError(f"{fault}: expected rejection without outputs")
    if fault in ("image", "width"):
        if diag["instance"] != TOP+".shared" or diag["event"] is not None or "trace" in reply:
            raise ValueError(f"{fault}: incorrect binding or image error")
        code, path, word, pin = {
            "image": ("E_IMAGE", "data.hex", "?", "DATA"),
            "width": ("E_TYPE", TOP+".xdl", "araddr", "d_arid"),
        }[fault]
        if diag["code"] != code:
            raise ValueError(f"missing {code}")
        check_span(files, diag["primary"], path, word)
        check_span(files, diag["secondary"], SHARED, pin)
        return info
    if fault == "priority":
        signal, actual = "grant_dma", 1
        n = next(i for i, (_, a, _) in enumerate(case.rows, 1) if a["c_req"] and a["d_req"])
    elif fault == "retry":
        signal, actual = "d_bresp", 0
        n = next(i for i, (_, a, _) in enumerate(case.rows, 1) if a["d_bvalid"] and a["d_bresp"])
    else:
        raise ValueError(f"unknown fault {fault}")
    pins, after, _ = case.rows[n-1]
    event = dict(kind="sample", index=n, phase="after", inputs=pins, signal=signal,
                 expected=after[signal], actual=actual)
    if (diag["code"] != "E_MISMATCH" or diag["instance"] != TOP or after[signal] == actual
            or encode(diag["event"]) != encode(event) or diag["secondary"]["line"] != n
            or diag["secondary"]["file"] != "vectors.jsonl"
            or encode(reply["trace"]) != encode(samples(case.rows[:n-1]))):
        raise ValueError(f"incorrect {fault} failure or successful prefix")
    check_span(files, diag["primary"], TOP+".xdl", signal)
    return info | dict(sample=n, signal=signal, expected=after[signal], actual=actual)


def paired(work, compiler, warm, case, files, *, wanted=None, changed=None, fault=None):
    msg = dict(version=1, top=case.args[0], libs=sorted(sources(files).keys()-{case.args[0]}),
               images=IMAGES, engine="interpreter", sim="vectors.jsonl", emit=["ir", "map", "sv", "v"])

    def check(process, rebuilt):
        reply = request(process, msg)
        if fault:
            if reply["ok"] is not False:
                raise ValueError(f"undetected {fault}")
            return reply
        if (reply["ok"] is not True or reply["top"] != TOP or sorted(reply["rebuilt"]) != sorted(rebuilt)
                or sorted(reply["reused"]) != sorted(case.graph.keys()-rebuilt)
                or reply["plan_reused"] is not (not rebuilt)
                or reply["timing_rebound"] is not bool(rebuilt)
                or fingerprint(encode(reply["trace"])) != wanted):
            raise ValueError(f"incorrect replay or invalidation, expected {sorted(rebuilt)}, "
                             f"got {reply.get('rebuilt') or reply.get('diagnostic')}")
        return reply["artifacts"]

    with session(work, compiler, errors=bool(fault)) as cold:
        clean = check(cold, set(case.graph))
    cached = check(warm, changed)
    if encode(clean) != encode(cached):
        raise ValueError("warm artifacts or diagnostic differ from fresh build")
    if fault:
        return diagnose(cached, case, files, fault)
    return cached, artifacts(cached, files)


def delivery(work, cmd, current, outputs, prior, restored):
    if not restored:
        save(work, current, outputs)
    result = success(invoke(work, cmd, "--verify-map", current+".map",
                            "--verify-v", current+".v", "--verify-sv", current+".sv"))
    if json.loads(result) != dict(ok=True, top=TOP, verified=["map", "sv", "v"]):
        raise ValueError("incomplete map verification")
    if not prior:
        # A semantic no-op still changes the bytes sealed by the delivery map.
        image = work / IMAGES["DATA"]
        original = image.read_bytes()
        try:
            image.write_bytes(original + b"\n")
            verify(work, cmd, current, error=("E_STALE_MAP", 'changed input "DATA"'))
        finally:
            image.write_bytes(original)
        mapping = outputs["map"]
        wrong = mapping | {"paths": mapping["paths"] | {"DmaSoc.shared": "BootRom"}}
        save(work, "mixed", outputs | {"map": wrong})
        verify(work, cmd, "mixed", error=("E_STALE_MAP", "paths"))
    else:
        core_switch = prior.split("-")[0] != current.split("-")[0]
        reason = "sources" if core_switch else 'changed input "CODE"'
        verify(work, cmd, prior, error=("E_STALE_MAP", reason))
        for ext in ("v", "sv"):
            verify(work, cmd, current, error=(f"E_STALE_RTL: {ext} ",), stale_rtl=(prior, ext))
