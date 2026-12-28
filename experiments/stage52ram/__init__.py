"""Exercise overlapping masked updates and read gating at every logical bit."""
from hashlib import sha256
import json
from pathlib import Path

from ..stage39b.shared import FULL, require, word
from ..stage42ecp.boundary import MASKS, DATA, targeted

HERE = Path(__file__).resolve().parent
DEPTHS = (256, 512)
VARIANTS = ("forward_sv", "forward_il", "manual_sv")
CASES = [(d, v, f"{d}_{v}") for d in DEPTHS for v in VARIANTS]


def hash_text(text):
    return sha256(text.encode()).hexdigest()


def patterns(depth):
    # Reuse the exact 42a test pin inputs and independently derive their output.
    yield 1, 1, 13, 0, 13, DATA, 0
    for mask in MASKS:
        for read, write in ((1, 1), (1, 0), (0, 0)):
            yield 0, read, 13, write, 13, DATA, mask
    # Restore address 13, then read every initialized word. Every later write
    # toggles exactly one bit. Other bits would change if the mask were ignored.
    yield 0, 0, 13, 1, 13, word(13), FULL
    for addr in range(depth):
        yield 0, 1, addr, 0, addr, 0, 0
    for i in range(depth):
        addr = (i >> 1) + (i & 1) * (depth//2)
        for lane in range(16):
            data = word(addr) ^ ((1 << lane)-1) ^ FULL
            yield 0, 1, addr, 1, addr, data, 1 << lane
            yield 0, 1, addr, 0, addr, data, FULL
            # Hold the response while changing the read address.
            yield 0, 0, addr ^ (depth//2), 0, addr, data, FULL
            yield 0, 1, addr, 0, addr, data, FULL
    yield 1, 1, depth-1, 1, depth-1, 0, FULL
    for addr in reversed(range(depth)):
        yield 0, 1, addr, 0, addr, 0, FULL
    yield 0, 0, 0, 0, 0, 0, FULL


def vectors(depth):
    cells = [word(i) for i in range(depth)]
    inputs, expected, checks = [], [], []
    q = delayed = 0
    for n, row in enumerate(patterns(depth), 1):
        rst, re, ra, we, wa, data, mask = row
        inputs.append(" ".join(f"{x:x}" for x in row))
        sample = dict(inputs=dict(zip(("rst", "re", "raddr", "we", "waddr", "wdata", "mask"), row)))
        if n != 1:
            expected.append(f"{n} P {q:016b} {delayed:016b}")
            sample["before"] = dict(q=q, delayed=delayed)
        if rst:
            q = delayed = 0
        else:
            if we:
                cells[wa] = cells[wa] ^ ((cells[wa] ^ data) & mask)
            delayed = q
            if re:
                q = cells[ra]
        sample["expect"] = dict(q=q, delayed=delayed)
        expected.append(f"{n} S {q:016b} {delayed:016b}")
        checks.append(json.dumps(sample, separators=(",", ":")))
    require(cells == [word(i) ^ FULL for i in range(depth)], "missing write or reset erasure")
    count = 1 + 3*len(MASKS)
    probe = "\n".join(inputs[:count])+"\n"
    trace = "\n".join([*expected[:2*count-1], f"END {count}"])+"\n"
    require(targeted() == (probe, trace), "different ECP5 masks or oracle")
    expected.append(f"END {n}")
    return tuple("\n".join(rows)+"\n" for rows in (inputs, expected, checks))
