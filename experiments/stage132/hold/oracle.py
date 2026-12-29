"""Two sample sources feed one logical byte tape. The two read cursors are independent."""

from collections import Counter
from random import Random

from experiments.stage78lang import require, word

FAULTS = ("priority", "patch_lane", "mask", "lost_hold", "cursor", "read_new")
OUTPUTS = dict(grant=2, stream=8, view=8)


def inputs(depth):
    a = (depth - 1).bit_length()
    return dict(clk=1, rst=1, sample=1, slot=a, pair=16, lanes=16, patch=1,
                byte_id=a + 1, value=8, bits_on=8, play=1, offset=a + 1, inspect=1, probe=a + 1)


def stimuli(d):
    # rst, sample, slot, pair, lanes, patch, byte_id, value, bits_on, play, offset, inspect, probe
    yield 1, 1, 0, 65535, 65535, 1, 0, 99, 255, 1, 1, 1, 0
    for i in range(d):
        yield 0, 1, i, (0x392A + 2571 * i) % 65536, 65535, 0, 0, 0, 0, 0, 0, 0, 0
    yield 0, 1, 0, 0xFA51, 0xA507, 0, 0, 0, 0, 1, 1, 1, 0
    yield 0, 0, 0, 0, 0, 1, 1, 5, 0xCF, 1, 0, 0, 3
    yield 0, 1, 0, 0xFF39, 0, 1, 1, 6, 255, 1, 1, 1, 0
    yield 0, 0, 0, 0, 0, 0, 1, 6, 255, 0, 0, 1, 1
    rng = Random(132000 + d)
    for i in range(384):
        slot = rng.randrange(d)
        byte_id = rng.choice((slot * 2, slot * 2 + 1, rng.randrange(2*d)))
        offsets = [slot * 2, slot * 2 + 1, byte_id, rng.randrange(2*d)]
        yield (int(i in (116, 117, 300)), rng.getrandbits(1), slot, rng.getrandbits(16),
               rng.choice((0, 65535, rng.getrandbits(16))), rng.getrandbits(1), byte_id,
               rng.getrandbits(8), rng.choice((0, 255, rng.getrandbits(8))),
               rng.getrandbits(1), rng.choice(offsets), rng.getrandbits(1), rng.choice(offsets))
    # Reset on attempted writes and look in both directions across the entire tape.
    yield 1, 1, d - 1, 65535, 65535, 1, 0, 7, 255, 1, 0, 1, 0
    for i in range(2*d):
        yield 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, i, 1, 2*d - 1 - i


def trace(depth, fault=None):
    tape = [None] * (2 * depth)
    state = {key: "x" * width for key, width in OUTPUTS.items()}
    rows = []
    count = Counter()
    for event in stimuli(depth):
        pins = dict(zip(inputs(depth), (0, *event), strict=True))
        rows.append((pins, state.copy()))
        rst, sample, slot, pair, mask, patch, idx, data, bits, play, a, inspect, b = event
        if rst:
            state = {key: "0" * width for key, width in OUTPUTS.items()}
            count["reset_drop"] += bool(sample or patch)
        else:
            count["contested"] += sample and patch
            count["same_word_contested"] += sample and patch and slot == idx // 2
            if sample and not (patch and fault == "priority"):
                count["samples"] += 1
                if fault == "mask":
                    mask = 65535
                writes = [(2*slot + i, byte, lane) for i, (byte, lane) in
                          enumerate(zip(pair.to_bytes(2, "little"), mask.to_bytes(2, "little")))]
                state["grant"] = "01"
            elif patch:
                count["patches"] += 1
                writes = [(idx ^ (fault == "patch_lane"), data, bits)]
                state["grant"] = "10"
            else:
                writes = []
                state["grant"] = "00"

            active = {at for at, _, lane in writes if lane}
            old = {}
            for at, byte, lane in writes:
                old[at] = tape[at]
                require(old[at] is not None or lane == 255, "partial initialization")
                tape[at] = (byte & lane) | ((old[at] or 0) & ~lane)
                count["partial_bytes"] += 0 < lane < 255
                count["masked_off_bytes"] += lane == 0

            if fault == "lost_hold":
                inspect |= play
            if fault == "cursor":
                b = a
            for pin, en, at in (("stream", play, a), ("view", inspect, b)):
                if en:
                    count["reads"] += 1
                    count["collisions"] += at in active
                    value = tape[at] if fault == "read_new" else old.get(at, tape[at])
                    require(value is not None, "read before initialization")
                    state[pin] = word(value, 8)
                elif play or inspect:
                    count["single_hold"] += 1

        rows.append((dict(pins, clk=1), state.copy()))
    require(min(count.values()) > 0 and count["same_word_contested"] < count["contested"], count)
    return rows, dict(count, cycles=len(rows)//2)
