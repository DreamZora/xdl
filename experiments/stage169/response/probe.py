"""Check acceptance and delivery at the endpoints without inspecting internal state."""

import json
import subprocess
from types import SimpleNamespace

from experiments.stage78lang.replay import call, require, word
from experiments.stage132.score.hardware import hardware
from experiments.stage141events.__main__ import encode
from .variants import REPLY


INPUTS = dict(clk_src=1, clk_dst=1, rst_src=1, rst_dst=1, src_data=33, src_valid=1, dst_ready=1)
OUTPUTS = dict(src_ready=1, dst_data=33, dst_valid=1)
WORDS = [0x1_FFFFFFFF, 0, 0x1_00000000, 0xA5A5A5A5, 0x1_5A5A5A5A, 8, 1, 0x80000000]


def calendar(blocked, cut):
    # In an empty mailbox data is transferable on the fourth later receiver
    # edge. The sender may post again on the third edge after retirement.
    # A full reverse cut cannot refill on the same edge it drains.
    posted, transferred = [], []
    next_send = 0
    for _ in WORDS:
        posted.append(next_send)
        seen = next_send + 4
        space = transferred[-1] + 1 if transferred else 0
        retired = max(seen, space if cut else blocked)
        transferred.append(max(retired, blocked))
        next_send = retired + 3
    return posted, transferred


def vectors(blocked, cut):
    posted, transferred = calendar(blocked, cut)

    def expected(edge):
        i = sum(t < edge for t in transferred)
        shown = i < len(WORDS) and posted[i] + 4 <= edge
        ready_at = posted + [transferred[-1] + 3]
        ready = edge in ready_at or edge > ready_at[-1]
        return dict(src_ready=int(ready), dst_valid=int(shown), dst_data=WORDS[i] if shown else 0)

    rows = []
    for edge in range(-1, transferred[-1] + 5):
        i = sum(t < edge for t in posted)
        live = edge >= 0 and i < len(WORDS)
        for level in (0, 1):
            inputs = dict(clk_src=level, clk_dst=level, rst_src=int(edge < 0), rst_dst=int(edge < 0),
                          src_valid=int(live), src_data=WORDS[i] if live else 0,
                          dst_ready=int(edge >= blocked))
            row = dict(inputs=inputs)
            if edge + level >= 0:
                row["expect"] = expected(edge + level)
            rows.append(row)
    return rows


def measure(work, cmd, rows, blocked, engine):
    (work / "path.jsonl").write_bytes(encode(rows))
    trace = list(map(json.loads, call(work, *cmd, "--events", "path.jsonl",
                                     "--engine", engine).splitlines()))
    require(trace.pop() == dict(engine=engine, status="ok", events=len(rows), checked=len(rows)-1),
            "incomplete endpoint replay")
    accepted, delivered, data = [], [], []
    for index in range(2, len(rows), 2):
        pins, actual = rows[index]["inputs"], trace[index]["after"]
        edge = index // 2 - 1
        if pins["src_valid"] and actual["src_ready"]:
            accepted.append(edge)
        if actual["dst_valid"] and pins["dst_ready"]:
            delivered.append(edge)
            data.append(actual["dst_data"])
    require(data == WORDS, data)
    stats = dict(sent=accepted, received=delivered)
    if blocked:
        stats["held"] = sum(t < blocked for t in accepted)
    else:
        stats["latency"] = delivered[0] - accepted[0]
        intervals = {b - a for a, b in zip(delivered, delivered[1:])}
        require(stats["latency"] == 4 and intervals == {7}, stats)
        stats["interval"] = intervals.pop()
    return stats


def exercise(work, box, engine, synth):
    cmd = [*box, *REPLY]
    result = {}
    cases = []
    for blocked in (0, 20):
        rows = vectors(blocked, True)
        result["blocked" if blocked else "saturated"] = measure(work, cmd, rows, blocked, engine)
        if synth:
            for row in rows:
                cases.append((row["inputs"], {k: word(v, OUTPUTS[k]) for k, v in row.get("expect", {}).items()}))
    if synth:
        case = SimpleNamespace(name="reply path", top="reply_path",
                               inputs=INPUTS, outputs=OUTPUTS, rows=cases)
        result["hardware"] = hardware(work, cmd, case, None, {})
    require(result["blocked"]["held"] == 2, result)
    # Bypassing the second slot is legal and also preserves the short fabric
    # trace. The separate blocked test must reject the change on src_ready.
    source = (work / "reply_path.xum").read_text()
    require(source.count("MODE = 2") == 1, "expected one explicit cut")
    (work / "bypass.xum").write_text(source.replace("MODE = 2", "MODE = 4"))
    bypass = [*box, "bypass.xum", *REPLY[1:]]
    reason = call(work, *box, "wiring", "check", "reply.json", "bypass.xum", *REPLY[1:], fails=True)
    require("reply_path.spill.MODE: expected 2, got 4" in reason, reason)
    bad = subprocess.run([*bypass, "--events", "path.jsonl", "--engine", engine],
                         cwd=work, capture_output=True, text=True, timeout=30)
    witness = "E_MISMATCH: event 16 signal=src_ready expected=1 actual=0"
    require(bad.returncode == 1 and witness in bad.stderr, bad.stderr[:500])
    result["fault"] = witness
    result["bypass"] = measure(work, bypass, vectors(20, False), 20, engine)
    require(result["bypass"]["held"] == 1, result)
    require(result["blocked"] == measure(work, cmd, vectors(20, True), 20, engine), "recovery")
    return result
