"""Frozen port oracle: choose an entire source first; only then update saved state."""
from itertools import product
from random import Random


def choose(sources, valid, prefer):
    for port in (prefer, 1 - prefer):
        if valid & (1 << port):
            return sources[port]
    return None


def selector(width=4, reversed_fields=False):
    inputs = dict(clk=1, rst=1, sample=1, prefer_spare=1, online=2,
                  live=4, spare=4, live_bias=width, spare_bias=width,
                  estimate=4, last_tick=4)
    outputs = dict(recorded=4, correction=width, negative=1, age=4, stale=1, alarm=1)
    rng = Random(1390)
    controls = [(1, 1, 1, 3), (0, 1, 0, 2), (0, 0, 1, 1), (0, 1, 1, 0)]
    controls += list(product(range(2), range(2), range(2), range(4))) * 16
    held, stale = (0, 0, 0), True

    def snapshot():
        reading, correction, age = held
        fault = (reading >> (3 if reversed_fields else 0)) & 1
        return dict(recorded=reading, correction=correction,
                    negative=correction >> (width - 1), age=age, stale=int(stale),
                    alarm=int(not stale and fault))

    rows = []
    for i, (rst, sample, prefer, mask) in enumerate(controls):
        pins = {k: rng.getrandbits(w) for k, w in inputs.items() if k != "clk"}
        pins.update(rst=rst, sample=sample, prefer_spare=prefer, online=mask)
        if i == 1:
            pins.update(live=2, spare=9, live_bias=0, spare_bias=1 << (width-1), estimate=1, last_tick=14)
        row = dict(inputs=pins)
        if rows:
            row["before"] = snapshot()
        if rst:
            held, stale = (0, 0, 0), True
        elif sample:
            picked = choose([(pins["live"], pins["live_bias"], pins["estimate"]),
                             (pins["spare"], pins["spare_bias"], pins["last_tick"])],
                            mask, prefer)
            stale = picked is None
            if not stale:
                held = picked
        row["expect"] = snapshot()
        rows.append(row)
    return inputs, outputs, rows


def mailbox():
    inputs = dict(clk=1, rst=1, stall=1, cancel=1, prefer_b=1, a_ok=1, b_ok=1,
                  a=5, b=5, a_delta=5, b_delta=5, a_port=5, b_port=5)
    outputs = dict(head=5, amount=5, port_id=5, valid=1)
    rng = Random(1391)
    controls = list(product(range(2), repeat=6)) * 8
    rng.shuffle(controls)
    controls[:0] = [(1, 0, 0, 0, 1, 1), (0, 0, 0, 0, 0, 1), (0, 1, 0, 1, 1, 0)]
    rows = []
    state = dict.fromkeys(outputs, 0)
    for rst, hold, clear, prefer, va, vb in controls:
        pins = {k: rng.getrandbits(w) for k, w in inputs.items() if k != "clk"}
        pins.update(rst=rst, stall=hold, cancel=clear, prefer_b=prefer, a_ok=va, b_ok=vb)
        row = dict(inputs=pins)
        if rows:
            row["before"] = dict(state)
        if rst:
            state = dict.fromkeys(outputs, 0)
        elif clear:
            state["valid"] = 0
        elif not hold:
            source = choose(["a", "b"], va + 2*vb, prefer)
            if source:
                state = dict(head=pins[source], amount=pins[source+"_delta"],
                             port_id=pins[source+"_port"], valid=1)
            else:
                state["valid"] = 0
        row["expect"] = dict(state)
        rows.append(row)
    return inputs, outputs, rows


# Each mutation is applied in isolation, then undone.
FAULTS = {
    "same_width": ("in spare: Reading", "in spare: Ticket"),
    "lost_sign": ("in spare_bias: sint[W]", "in spare_bias: uint[W]"),
    "wrong_station": ("second, live, spare", "second, spare, live"),
    "bias_hold": ("found & sample, bias, offset", "found & sample, offset, bias"),
}
