"""N2's numerical oracle with independent synchronous reset expectations."""
from ..full.oracle import CLEAR, OUTPUTS, vectors
from ..oracle import trace

INPUTS = dict(clk=1, rst=1, start=1, a_in=128, b_in=128)
PULSES = {("negate", 3), ("random1", 7), ("random10", 14)}


def events():
    """Preserve N0's rising edges. Reset has priority over start on both aborts."""
    previous = dict.fromkeys(OUTPUTS)
    for sample, pair in zip(trace(), pairs(vectors()), strict=True):
        rise = pair[1]
        p = rise["inputs"]
        pins = dict(rst=1 - p["rst_n"], start=p["start"], a_in=p["a_in"], b_in=p["b_in"])
        if pins["rst"] and sample.case != "reset":
            pins.update(start=1, a_in=0x55, b_in=0xaa)
        # A low-clock change of rst must keep the exact pre-reset outputs.
        yield dict(inputs=dict(clk=0, **pins), expect=previous)
        previous = rise["expect"]
        yield dict(inputs=dict(clk=1, **pins), expect=previous)
        if (sample.case, sample.cycle) in PULSES:
            # The entire pulse is between rising edges. A falling edge during
            # the second pulse also distinguishes an accidental dual edge.
            for clock, reset in [(1, 1), (0 if sample.cycle == 7 else 1, 0)]:
                yield dict(inputs=dict(pins, clk=clock, rst=reset), expect=previous)


def pairs(items):
    return zip(items, items, strict=True)


def samples(rows):
    """Implicit single-edge mode omits the three pulses and the unknown prelude."""
    old = 0
    result = []
    for row in rows:
        pins = row["inputs"].copy()
        clk = pins.pop("clk")
        if clk and not old:
            result.append((pins, row["expect"]))
        old = clk
    return result


def workload(rows):
    steps = samples(rows)
    starts = done = last = 0
    for (p, observed), reference in zip(steps, trace(), strict=True):
        if p["rst"]:
            if observed != CLEAR:
                raise ValueError("reset failed to clear all observations")
            continue
        starts += p["start"]
        done += observed["done"]
        last += reference.cycle == 15
    counts = dict(starts=starts, done=done, complete=last, edges=len(steps), events=len(rows))
    if counts != dict(starts=55, done=54, complete=53, edges=870, events=1746):
        raise ValueError(f"unexpected N3.1 coverage: {counts}")
    return counts
