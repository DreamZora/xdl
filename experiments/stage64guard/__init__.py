"""Delivery checks for the coordinated, synchronous reset of BufferedMeter."""
from hashlib import sha256
import json
from pathlib import Path
import re

from xumi_tools.coverage import decode, require, table
from xumi_tools.replay import pack
from ..stage64flow import DUT

HERE = Path(__file__).resolve().parent
CLEAR = {"tx": dict(ready=1, queued=0, sent=0), "rx": dict(pending=0, received=0)}
CONTROL = ("tx_rst", "rx_rst", "offer", "take")


class Violation(ValueError):
    def __init__(self, event, code, detail):
        self.event, self.code, self.detail = event, code, detail
        super().__init__(f"event {event} {code}: {detail}")


def inspect(rows):
    """Stream complete JSONL vectors. Track transactions, without modelling toggle flops."""
    fingerprint = sha256()
    before = dict.fromkeys(DUT.outputs)
    prev = dict.fromkeys(DUT.inputs, 0)
    edges = dict(tx=0, rx=0)
    waiting = set()
    outstanding = accepted = delivered = canceled = 0
    requests = staggered = masked_tx = masked_rx = n = 0
    for n, raw in enumerate(rows, 1):
        fingerprint.update(raw)
        try:
            row = decode(raw)
            table(row, "inputs expect", "event")
            levels, after = row["inputs"], row["expect"]
            pack(levels, DUT.inputs)
            table(after, " ".join(DUT.outputs), "observation")
            require(all(v is None or type(v) is int and 0 <= v < 2**DUT.outputs[k]
                        for k, v in after.items()), "invalid output word")
        except ValueError as exc:
            raise Violation(n, "E_VECTOR", str(exc)) from exc

        active = {k for k in CLEAR if levels[k+"_clk"] and not prev[k+"_clk"]}
        held = {k for k in CLEAR if levels[k+"_rst"]}
        prior = {k for k in CLEAR if prev[k+"_rst"]}
        if n == 1 and (active or len(held) != 2):
            raise Violation(n, "E_START", "start with clocks low and both resets asserted")
        if held - prior:
            if prior or len(held) != 2:
                raise Violation(n, "E_UNPAIRED", "both resets must rise together")
            requests += 1
            waiting = set(CLEAR)
            canceled += outstanding
            outstanding = 0
        if prior - held:
            if waiting:
                raise Violation(n, "E_EARLY", f"missing reset edge on {','.join(sorted(waiting))}")
            staggered += int(bool(held))
        if active and any(prev[k] != levels[k] for k in CONTROL):
            raise Violation(n, "E_SETUP", "control changed on a rising edge")

        # Edges on opposite sides cannot complete each other's reset obligation.
        waiting.difference_update(active)
        for domain, clear in CLEAR.items():
            current = {k: after[k] for k in clear}
            if domain not in active:
                if any(before[k] != current[k] for k in clear):
                    raise Violation(n, "E_HOLD", f"{domain} changed without a rising edge")
            elif domain in held:
                if current != clear:
                    raise Violation(n, "E_CLEAR", f"{domain} failed to clear on its reset edge")
            elif None in current.values():
                raise Violation(n, "E_UNKNOWN", f"unknown {domain} output after reset")
            edges[domain] += domain in active

        # Use the old ready/pending. During held reset the pins may be high.
        take_tx = levels["offer"] and before["ready"] == 1 and "tx" in active
        take_rx = levels["take"] and before["pending"] == 1 and "rx" in active
        masked_tx += take_tx and "tx" in held
        masked_rx += take_rx and "rx" in held
        push = take_tx and "tx" not in held
        pop = take_rx and "rx" not in held
        if "tx" in active - held:
            if after["sent"] != (before["sent"] + push) % 8:
                raise Violation(n, "E_ACCEPT", "wrong accepted count")
            delta = before["queued"] + push - after["queued"]
            if delta not in (0, 1) or delta > before["queued"] or after["ready"] != (after["queued"] < 3):
                raise Violation(n, "E_QUEUE", "illegal queue occupancy or ready")
        if "rx" in active - held:
            if after["received"] != (before["received"] + pop) % 8:
                raise Violation(n, "E_DELIVER", "wrong delivered count")
            if after["pending"] and outstanding <= before["queued"]:
                raise Violation(n, "E_BALANCE", "pending without a previous launch")
            if before["pending"] and after["pending"] != int(not pop):
                raise Violation(n, "E_PENDING", "pending must hold until transfer and then drop")
        if not waiting:
            if pop and outstanding <= before["queued"]:
                raise Violation(n, "E_BALANCE", "delivery without a launched token")
            outstanding += push - pop
            if not after["pending"] <= outstanding - after["queued"] <= 1:
                raise Violation(n, "E_BALANCE", "queue and pending exceed transaction bounds")
        accepted += push
        delivered += pop
        prev, before = levels, after
    if not n or prev["tx_rst"] or prev["rx_rst"]:
        raise Violation(n+1, "E_INCOMPLETE", "trace ended before a complete startup or reset release")
    return dict(events=n, vectors=fingerprint.hexdigest(), edges=edges, resets=requests,
                staggered=staggered, masked_tx=masked_tx, masked_rx=masked_rx,
                accepted=accepted, delivered=delivered, canceled=canceled, outstanding=outstanding)


def bind(stats, report):
    """Associate an existing, trusted replay report with exactly these events."""
    require(isinstance(report, dict), "expected a replay report")
    inputs = report.get("inputs")
    table(inputs, "contract netlist vectors", "replay inputs")
    require(all(type(h) is str and re.fullmatch("[0-9a-f]{64}", h) for h in inputs.values()),
            "invalid replay digest")
    require(inputs["vectors"] == stats["vectors"], "replay is for different vectors")
    counts = {k+"_clk": dict(edge="rising", checked=v) for k, v in stats["edges"].items()}
    expected = dict(format="xumi-replay-v1", top=DUT.top, status="passed", functional_replay="passed",
                    checked=stats["events"], events=stats["events"], warmup=0, binding="checked",
                    outputs=DUT.outputs, mismatches=0, clocks=counts,
                    pins=dict(checked=22, status="passed", mismatches=[]), first=None)
    for key, value in expected.items():
        require(key in report and json.dumps(report[key], sort_keys=True) == json.dumps(value, sort_keys=True),
                f"missing or inconsistent replay {key}")
    return inputs
