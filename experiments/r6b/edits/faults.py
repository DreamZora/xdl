"""Pair rejected edits and cross-check a mutation missed by whole-system traces."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ...conv.edits.session import session
from ...r5.edits import fingerprint, sources
from ...r5.edits.__main__ import EMIT
from ...stage5.runner import edit
from ...stage6a.oracle import vectors_text
from ...stage7d.check_session import request
from ...stage7d.long_session import apply, encode
from ...stage8b.system import IMAGES
from ..traps import Plan
from . import NEW, check_span

PIPE = NEW + ".xdl"
FAULTS = {
    "redirect": ("(successor != fallthrough)", "0"),
    "irq": ("killed | (arbitrate & csr.interrupt)", "killed"),
}


def mutate(files, fault):
    return files | {PIPE: edit(files[PIPE], *FAULTS[fault])}


def rejected(work, compiler, warm, case, files):
    msg = dict(version=1, top=case.args[0], libs=sorted(sources(files).keys()-{case.args[0]}),
               images=IMAGES, engine="interpreter", sim="vectors.jsonl", emit=EMIT)
    with session(work, compiler, errors=True) as cold:
        fresh = request(cold, msg)
    cached = request(warm, msg)
    if cached["ok"] is not False or encode(cached) != encode(fresh):
        raise ValueError("missing failure or different cached diagnostic and prefix")
    return cached


def mismatch(reply, rows, instance, signal, actual, n):
    diag = reply["diagnostic"]
    event = diag["event"]
    prefix = [dict(sample=i, after=a, before=b) for i, (_, a, b) in enumerate(rows[:n-1], 1)]
    pins, post, _ = rows[n-1]
    wanted = dict(kind="sample", index=n, phase="after", inputs=pins, signal=signal,
                  expected=1-actual, actual=actual)
    if (reply["ok"] is not False or "artifacts" in reply or diag["code"] != "E_MISMATCH"
            or diag["instance"] != instance or encode(event) != encode(wanted)
            or post[signal] != 1-actual or encode(reply["trace"]) != encode(prefix)):
        raise ValueError(f"unexpected witness for {instance}.{signal} at {n}")
    return dict(sample=n, signal=signal, actual=actual, expected=1-actual, primary=diag["primary"])


def redirect(reply, bus, files, rows):
    """The first taken branch at +0x70 bypasses +0x74 (read mip) in both images."""
    n = {"axi": 254, "ahb": 217}[bus]
    evidence = mismatch(reply, rows, "NativeMcu", "retire", 1, n)
    check_span(files, evidence["primary"], "NativeMcu.xdl", "retire")
    branch = n - (5 if bus == "axi" else 4)
    edge = rows[branch-1][2]
    fetch, response = rows[n-3][2], rows[n-1][2]
    if (not edge["retire"] or edge["pc"] != 0x80000070 or edge["next_pc"] != 0x8000007c
            or not (fetch["s0_arvalid"] and fetch["s0_arready"]) or fetch["s0_araddr"] != 0x80000074
            or bus == "axi" and not (response["m0_rvalid"] and response["m0_rready"])
            or bus == "ahb" and not response["hready"]
            or response["m0_rdata" if bus == "axi" else "hrdata"] != 0x34402373):
        raise ValueError("expected the skipped instruction's return at the failure edge")
    return evidence | dict(branch=branch, fetch=n-2)


def directed(compiler, files, graph):
    """Run the *same* IRQ edit on the independently scheduled local port."""
    plan = Plan()
    plan.simultaneous()
    rows = plan.rows
    rows[0] = rows[0][0], rows[0][1], None
    libs = sorted(name+".xdl" for name in graph[NEW].values())
    inputs = {p: files[p] for p in libs + [PIPE]}
    inputs["vectors.jsonl"] = vectors_text(SimpleNamespace(vectors=rows))
    msg = dict(version=1, top=PIPE, libs=libs, sim="vectors.jsonl", engine="interpreter", emit=["sv"])
    broken = mutate(inputs, "irq")
    with TemporaryDirectory(prefix="xumi-r6b-local-") as tmp:
        work = Path(tmp)
        apply(work, {}, inputs)
        with session(work, compiler, errors=True) as proc:
            good = request(proc, msg)
            apply(work, inputs, broken)
            bad = request(proc, msg)
            apply(work, broken, inputs)
            repaired = request(proc, msg)
    trace = [dict(sample=i, after=a, before=b) for i, (_, a, b) in enumerate(rows, 1)]
    trace.append(dict(engine="interpreter", checked=len(rows), samples=len(rows), status="ok"))
    if (good["ok"] is not True or repaired["ok"] is not True or repaired["rebuilt"] != [NEW]
            or encode(good["trace"]) != encode(trace) or encode(repaired["trace"]) != encode(trace)
            or good["artifacts"] != repaired["artifacts"]):
        raise ValueError("local stimulus or repair failed")
    info = mismatch(bad, rows, NEW, "req_valid", 0, 16)
    p = info["primary"]
    if p["file"] != PIPE or "drive req_valid" not in broken[PIPE].splitlines()[p["line"]-1]:
        raise ValueError("unexpected location of local failure")
    return info | dict(samples=len(rows), mutated_sha256=fingerprint(broken[PIPE]))
