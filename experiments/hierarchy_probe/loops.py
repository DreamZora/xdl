"""The same interface can acquire a combinational dependency after an edit."""
import json
import re
import subprocess
from itertools import groupby
from types import SimpleNamespace

from ..stage5.runner import edit
from ..stage6a.oracle import vectors_text, verify_trace
from ..stage7a import session
from ..stage7a.runner import invoke, success
from ..syntax.check import simulate
from ..syntax.verify_rtl import write_dut

LOOP = """module Loop(out value: bit) {
    inst left = Pass(d = !right.q)
    inst right = Pass(d = left.q)
    drive value = left.q
}
"""
PASS = """module Pass(in d: bit, out q: bit) {
    drive q = d
}
"""
RING = """module Ring(in clk: clock, in rst: bit, out value: bit) {
    sync rising(clk) reset high(rst) {
        inst left = Stage(clk = clk, rst = rst, d = !right.q)
        inst right = Stage(clk = clk, rst = rst, d = left.q)
        drive value = right.q
    }
}
"""
STAGE = """module Stage(in clk: clock, in rst: bit, in d: bit, out q: bit) {
    sync rising(clk) reset high(rst) {
        inst inner = Relay(clk = clk, rst = rst, d = d)
        drive q = inner.q
    }
}
"""
RELAY = """module Relay(in clk: clock, in rst: bit, in d: bit, out q: bit) {
    sync rising(clk) reset high(rst) {
        reg stored: bit = 0
        next stored = d
        drive q = stored
    }
}
"""
DIRECT = edit(RELAY, "drive q = stored", "drive q = d")


def diagnostic(result, top):
    """Require both ends of every connection in the offending hierarchy."""
    error = result.stderr.strip()
    files = ["Loop", "Pass"] if top == "Loop" else ["Ring", "Stage", "Relay"]
    # A port can appear twice, for the caller connection and callee declaration.
    pins = re.findall(rf"\b{top}\.(?:left|right)(?:\.inner)?\.[dq]\b", error)
    chain = [pin for pin, _ in groupby(pins)]
    expected = []
    for side in ("left", "right"):
        path = f"{top}.{side}"
        expected.append(path + ".q")
        if top == "Ring":
            expected.extend((path + ".inner.q", path + ".inner.d"))
        expected.append(path + ".d")
    closed = any(chain == expected[i:] + expected[:i+1] for i in range(len(expected)))
    if (result.returncode != 1 or result.stdout or "E_COMB_LOOP:" not in error or not closed
            or not all(re.search(rf"{name}\.xdl:\d+:\d+", error) for name in files)):
        raise ValueError(f"incomplete combinational loop diagnostic: {error}")
    return error


def pure_loop(work, binary):
    (work / "Loop.xdl").write_text(LOOP)
    (work / "Pass.xdl").write_text(PASS)
    command = [binary, "Loop.xdl", "--lib", "Pass.xdl"]
    errors = [diagnostic(invoke(work, command, "--emit", mode), "Loop")
              for mode in session.MODES]
    if len(set(errors)) != 1:
        raise ValueError("loop diagnosis depends on the selected backend")
    return errors[0]


def ring_rows():
    # The two old values are read together. Simultaneous updates give a
    # four-state sequence, with a forced reset midway through another lap.
    left = right = 0
    rows = []
    for i in range(17):
        rst = int(i in (0, 7))
        before = dict(value=right)
        left, right = (0, 0) if rst else (1 - right, left)
        rows.append((dict(rst=rst), dict(value=right), before))
    return rows


def edit_ring(work, binary):
    """Run good, broken, restored through a single session and fresh processes."""
    (work / "Ring.xdl").write_text(RING)
    (work / "Stage.xdl").write_text(STAGE)
    (work / "Relay.xdl").write_text(RELAY)
    command = [binary, "Ring.xdl", "--lib", "Stage.xdl", "--lib", "Relay.xdl"]
    domain = SimpleNamespace(clock="clk", edge="rising", async_sync=False, reset="rst", active_high=True)
    design = SimpleNamespace(name="Ring", latch=None, domains={"main": domain},
                             inputs=dict(clk=1, rst=1), outputs=dict(value=1))
    case = SimpleNamespace(vectors=ring_rows())
    (work / "ring.jsonl").write_text(vectors_text(case))
    signatures, errors, valid = [], [], []
    with subprocess.Popen([*command, "--session"], cwd=work, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
        try:
            for leaf in (RELAY, DIRECT, RELAY):
                (work / "Relay.xdl").write_text(leaf)
                signatures.append(json.loads(success(invoke(
                    work, [binary, "Relay.xdl"], "--emit", "signature"))))
                artifacts = {}
                for mode in session.MODES:
                    hot = session.request(process, {}, mode)
                    cold = invoke(work, command, "--emit", mode)
                    if leaf == DIRECT:
                        errors.append(diagnostic(cold, "Ring"))
                        session.compare(hot, cold, mode, ("E_COMB_LOOP",))
                    else:
                        session.compare(hot, cold, mode, ())
                        artifacts[mode] = hot[mode]
                        if mode in ("v", "sv"):
                            write_dut(work, hot[mode], mode)
                            simulate(work, design, case.vectors, mode)
                trace = invoke(work, command, "--sim", "ring.jsonl")
                if leaf == DIRECT:
                    errors.append(diagnostic(trace, "Ring"))
                else:
                    verify_trace(case, success(trace))
                    valid.append(artifacts)
            out, err = process.communicate(timeout=15)
            if process.returncode != 1 or out or err:
                raise ValueError(f"unexpected session termination: {out!r} {err!r}")
        finally:
            if process.poll() is None:
                process.kill()
    if signatures[0] != signatures[1] or signatures[0] != signatures[2]:
        raise ValueError("relay signature changed with a body-only edit")
    if len(set(errors)) != 1 or valid[0] != valid[1]:
        raise ValueError("ring diagnostics or recovery differs across backends")
    return dict(diagnostic=errors[0], cold_warm_comparisons=3 * len(session.MODES),
                replayed_samples_per_snapshot=len(case.vectors))
