"""One logical table, two independent consumers. No DUT outputs feed the model."""

from random import Random

from experiments.stage78lang import require, word


SHAPES = {"calibrate": ((1, 2), (9, 8), (13, 5)), "palette": ((1, 1), (6, 4), (11, 7))}
FAULTS = ("wrong_reference", "lost_hold", "full_write", "early_forward")


def ports(top, w, d):
    a = max(1, (d - 1).bit_length())
    if top == "calibrate":
        return (dict(clk=1, rst=1, sample=1, probe=a, inspect=1, ref_id=a, loopback=1,
                     patch=1, slot=a, gain=w, lanes=w), dict(live=w, audit=w, fresh=2))
    return (dict(clk=1, rst=1, scan=2, freeze=2, left=a, right=a, mirror=1,
                 paint=1, index=a, pixel=w, mask=w), dict(west=w, east=w))


def stimuli(top, w, d):
    # rst, requests, stops, left, right, mirror, write, index, data, mask
    full = (1 << w) - 1
    rng = Random(119000 + w * 10 + d)
    yield 1, 0, 0, 0, 0, 0, 1, 0, full, full
    for i in range(d):
        yield 0, 0, 0, 0, 0, 0, 1, i, (3 + i * 23) & full, full
    other = 1 % d
    yield 0, 3, 0, 0, other, 0, 0, 0, 0, 0
    yield 0, 3, 0, 0, other, 1, 1, 0, full - 3 if w > 1 else 0, full & 0x1555
    yield 0, 1, 0, 0, other, 0, 1, other, full, 0
    yield 0, 2, 0, other, 0, 0, 1, other, 0, full
    yield 1, 3, 0, 0, other, 0, 1, 0, full, full
    yield 0, 3, 0, 0, other, 0, 0, 0, 0, 0
    for i in range(256):
        stop = rng.randrange(4) if top == "palette" else 0
        left, right = rng.randrange(d), rng.randrange(d)
        index = rng.choice((left, right, rng.randrange(d)))
        yield (int(i in (52, 53, 219)), rng.randrange(4), stop, left, right,
               rng.randrange(2), rng.randrange(2), index, rng.getrandbits(w), rng.getrandbits(w))
    # Read back every location at each port after a resetting write attempt.
    yield 1, 3, 0, 0, 0, 1, 1, 0, full, full
    for i in range(d):
        yield 0, 3, 0, i, d - i - 1, 0, 0, 0, 0, 0


def trace(top, w, d, fault=None):
    _, outputs = ports(top, w, d)
    table = [None] * d
    state = {name: "x" * size for name, size in outputs.items()}
    data_pins = list(outputs)[:2]
    reads = [0, 0]
    same = collisions = partial = empty = both = held = blocked = 0
    full = (1 << w) - 1
    rows = []
    for rst, scan, stop, a, b, mirror, we, index, pixel, mask in stimuli(top, w, d):
        if top == "calibrate":
            pins = dict(sample=scan % 2, probe=a, inspect=scan // 2, ref_id=b, loopback=mirror,
                        patch=we, slot=index, gain=pixel, lanes=mask)
        else:
            pins = dict(scan=scan, freeze=stop, left=a, right=b, mirror=mirror,
                        paint=we, index=index, pixel=pixel, mask=mask)
        rows.append((dict(pins, clk=0, rst=rst), state.copy()))
        if rst:
            state = {name: "0" * size for name, size in outputs.items()}
            blocked += we
        else:
            addresses = (a, a if mirror or fault == "wrong_reference" else b)
            enable = scan & ~stop
            if top == "calibrate":
                state["fresh"] = word(enable, 2)
            if enable == 3:
                both += 1
                same += addresses[0] == addresses[1]
            if we:
                if table[index] is None:
                    require(mask == full, "incomplete initialization")
                old = table[index] or 0
                new = pixel if fault == "full_write" else (pixel & mask) | (old & ~mask)
                partial += 0 < mask < full
                empty += mask == 0
            for lane, addr in enumerate(addresses):
                if (enable >> lane) & 1 or (fault == "lost_hold" and lane and enable):
                    reads[lane] += 1
                    value = table[addr]
                    require(value is not None, "uninitialized read")
                    if we and addr == index and mask:
                        collisions += 1
                        if fault == "early_forward":
                            value = new
                    state[data_pins[lane]] = word(value, w)
                elif None not in table:
                    held += 1
            if we:
                table[index] = new
        rows.append((dict(pins, clk=1, rst=rst), state.copy()))
    require(min(*reads, same, collisions, empty, held, blocked) > 0, "incomplete coverage")
    require((w == 1 or partial) and (d == 1 or fault == "wrong_reference" or both > same), "missing masks or distinct addresses")
    return rows, dict(cycles=len(rows)//2, reads=reads, both=both, same_address=same,
                      held=held, collisions=collisions, masked=partial, zero_mask=empty, blocked=blocked)
