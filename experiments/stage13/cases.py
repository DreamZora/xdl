"""Arithmetic, transaction and event oracles with no compiler dependency."""

from dataclasses import dataclass
from itertools import product
import json
from pathlib import Path
from random import Random
from types import SimpleNamespace

from ..stage6b.cases import CASES
from ..syntax.check_fifo import vectors as queue_vectors

LIB = Path(__file__).resolve().parents[2] / "stdlib"
SITES = {"limit": "XNarrow$W$10$N$8", "slot": "XStored$W$9", "widen": "XExtend$W$8$E$2"}

# Each mutation runs against the first (default) specialization of its component.
FAULTS = {
    "XMaskMerge": ("(prior ^ replacement) & mask", "prior ^ replacement",
                   (1, "after", "merged", 0, 1)),
    "XExtend": ("cat(fill, data_in)", "cat(zeros, data_in)",
                (129, "after", "sign_ext", 65408, 128)),
    "XNarrow": ("overflow ? bound : tail", "tail", (129, "after", "saturated", 127, 128)),
    "XRoundRobin": ("!valid_a | prefer_b", "!valid_a", (2, "after", "take_a", 0, 1)),
    "XStored": ("ready & valid_in", "valid_in", (22, "after", "data_out", 3, 4)),
    "XFifo": ("(count != D) | ready_out", "count != D", (21, "before", "ready_in", 1, 0)),
    "XLevelSync": ("next held = data_in", "next held = !data_in", (6, "event", "held_out", 1, 0)),
}


@dataclass(frozen=True)
class Case:
    name: str
    params: dict
    inputs: dict
    outputs: dict
    vectors: list
    state_bits: int = 0
    latch = None

    @property
    def key(self):
        return self.name + "".join(f"_{k}{v}" for k, v in self.params.items())

    @property
    def domains(self):
        if "clk" not in self.inputs:
            return {}
        return {"default": SimpleNamespace(clock="clk", reset="rst", edge="rising",
                                           active_high=True, async_sync=False)}

    @property
    def sources(self):
        if self.name == "LimitStage":
            return [LIB / "examples/LimitStage.xdl",
                    *(LIB / "trial" / (name.split("$")[0] + ".xdl") for name in SITES.values())]
        return [LIB / "trial" / (self.name + ".xdl")]

    @property
    def graph(self):
        children = SITES if self.name == "LimitStage" else {}
        return {self.name: children, **{kind: {} for kind in children.values()}}


def masks(w):
    rng = Random(13)
    full = (1 << w) - 1
    cases = [(0, 1, 0), (full, 0, full), (1, 1, full), (0, full, full // 3)]
    if w <= 3:
        cases.extend(product(range(1 << w), repeat=3))
    else:
        cases.extend(tuple(rng.getrandbits(w) for _ in range(3)) for _ in range(128))
    rows = []
    for prior, replacement, mask in cases:
        merged = sum((1 << bit) & (replacement if mask & (1 << bit) else prior)
                     for bit in range(w))
        rows.append((dict(prior=prior, replacement=replacement, mask=mask),
                     dict(merged=merged, changed=int(merged != prior))))
    return Case("XMaskMerge", dict(W=w), dict(prior=w, replacement=w, mask=w),
                dict(merged=w, changed=1), rows)


def numbers(w, n):
    if w <= 10:
        return range(1 << w)
    rng = Random(1307)
    values = {0, 1, -1, 1 << (w - 1), (1 << (w - 1)) - 1}
    for bound in (-(1 << (n - 1)), (1 << (n - 1)) - 1):
        values.update((bound - 1, bound, bound + 1))
    values.update(rng.getrandbits(w) for _ in range(128))
    return sorted({v % (1 << w) for v in values})


def signed(value, w):
    return value - (1 << w) if value >= 1 << (w - 1) else value


def extend(w, e):
    vectors = [(dict(data_in=v), dict(zero_ext=v, sign_ext=signed(v, w) % (1 << (w + e))))
               for v in numbers(w, w)]
    return Case("XExtend", dict(W=w, E=e), dict(data_in=w),
                dict(zero_ext=w+e, sign_ext=w+e), vectors)


def narrow(w, n):
    rows = []
    limit = 1 << (n - 1)
    for v in numbers(w, n):
        x = signed(v, w)
        y = max(-limit, min(x, limit - 1))
        rows.append((dict(data_in=v), dict(low_bits=x % (1 << n), saturated=y % (1 << n),
                                           clipped=int(x != y))))
    return Case("XNarrow", dict(W=w, N=n), dict(data_in=w),
                dict(low_bits=n, saturated=n, clipped=1), rows)


def arbiter(w):
    # Maintain a service order and outstanding offers, not the RTL preference bit.
    rng = Random(13)
    pending = {}
    order = ["a", "b"]
    rows = []
    # Both request continuously, then B waits and A arrives during the stall.
    stimuli = [(1, "", 0)] + [(0, "ab", 1)] * 8 + [
        (1, "", 0), (0, "b", 0), (0, "a", 0), (0, "", 1), (0, "", 1),
        (0, "a", 0), (1, "ab", 1), (0, "", 1)]
    stimuli.extend((int(i == 80), rng.choice(("", "a", "b", "ab")), rng.randrange(2))
                   for i in range(200))
    stimuli.extend([(0, "", 1)] * 2)
    for reset, offers, ready in stimuli:
        for source in offers:
            pending.setdefault(source, rng.getrandbits(w))
        data = {s: pending.get(s, rng.getrandbits(w)) for s in order}
        pins = dict(rst=reset, sink_ready=ready, valid_a=int("a" in pending), data_a=data["a"],
                    valid_b=int("b" in pending), data_b=data["b"])

        def choose():
            return next((s for s in order if s in pending), "a")

        def view():
            source = choose()
            return dict(take_a=ready * int(source == "a"), take_b=ready * int(source == "b"),
                        offer=int(bool(pending)), source_b=int(source == "b"), payload=data[source])

        before = view()
        if reset:
            order[:] = ["a", "b"]
        elif pending:
            winner = choose()
            order.remove(winner)
            order.insert(1 if ready else 0, winner)
        rows.append((pins, view(), before))
        if reset:
            pending.clear()
        elif ready and pending:
            del pending[winner]
    if pending:
        raise ValueError("arbiter did not drain")
    return Case("XRoundRobin", dict(W=w), dict(clk=1, rst=1, valid_a=1, data_a=w, valid_b=1,
                data_b=w, sink_ready=1), dict(take_a=1, take_b=1, offer=1, source_b=1, payload=w),
                rows, 1)


def buffer(w, depth=None):
    # Reuse the independent 8b deque. A stored slot also exposes its last input
    # during bubbles, including when the word just left.
    outputs = dict(ready_in=1, valid_out=1, data_out=w)
    rows = list(queue_vectors(w, depth or 1))
    inputs = dict(clk=1, rst=1, valid_in=1, data_in=w, ready_out=1)
    if depth is not None:
        outputs["used"] = depth.bit_length()
        bits = depth*w + depth.bit_length() + 2 * max(1, (depth-1).bit_length())
        return Case("XFifo", dict(W=w, D=depth), inputs, outputs, rows, bits)
    last = 0
    for pins, after, before in rows:
        del before["used"], after["used"]
        before["data_out"] = last
        if pins["rst"]:
            last = 0
        elif pins["valid_in"] and before["ready_in"]:
            last = pins["data_in"]
        after["data_out"] = last
    return Case("XStored", dict(W=w), inputs, outputs, rows, w + 1)


def example():
    rows = []
    for line in (LIB / "examples/short.jsonl").read_text().splitlines():
        row = json.loads(line)
        rows.append((row["inputs"], row["expect"], row.get("before", row["expect"])))
    return Case("LimitStage", {}, dict(clk=1, rst=1, valid_in=1, data_in=10, ready_out=1),
                dict(ready_in=1, valid_out=1, data_out=10, clipped=1), rows, 10)


def event_case(case):
    return SimpleNamespace(name="level", top=case.name, inputs=case.inputs,
                           outputs=case.outputs, events=case.vectors)


def cases():
    for w in (8, 1, 3, 65):
        yield masks(w)
    for w, e in ((8, 8), (1, 1), (16, 1), (65, 63), (65, 64)):
        yield extend(w, e)
    for w, n in ((10, 8), (3, 2), (17, 8), (65, 64)):
        yield narrow(w, n)
    for w in (8, 1, 17):
        yield arbiter(w)
        yield buffer(w)
    for w, d in ((8, 3), (1, 1), (17, 5), (8, 8)):
        yield buffer(w, d)
    level = next(c for c in CASES if c.name == "level")
    yield Case("XLevelSync", {}, dict.fromkeys(level.inputs, 1), dict.fromkeys(level.outputs, 1),
               list(level.events), 5)
    yield example()
