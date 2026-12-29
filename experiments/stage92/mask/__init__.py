"""Independent reference models for per-bit replacement and three clients."""

from functools import cache
from itertools import product
from pathlib import Path
from random import Random

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
DEFAULT = HERE.parent / "candidate"
WIDTHS = (1, 2, 3, 8, 32, 65)


@cache
def one(old, data, mask):
    possibilities = [("01" if c == "x" else c) for c in (old, data, mask)]
    outcomes = set()
    changes = set()
    for a, b, m in product(*possibilities):
        out = b if m == "1" else a
        outcomes.add(out)
        changes.add(str(int(out != a)))
    return (next(iter(outcomes)) if len(outcomes) == 1 else "x",
            next(iter(changes)) if len(changes) == 1 else "x")


def expected(old, data, mask):
    # Choices are independent across bits. A definite toggle anywhere
    # determines changed even when a different bit may toggle.
    bits = [one(*t) for t in zip(old, data, mask, strict=True)]
    merged = "".join(out for out, _ in bits)
    possible = {delta for _, delta in bits}
    return dict(merged=merged, changed="1" if "1" in possible else max(possible))


def words(width):
    if width <= 3:
        yield from product(map("".join, product("01x", repeat=width)), repeat=3)
        return
    for a, b, m in product("01x", repeat=3):
        yield a * width, b * width, m * width
    for index in range(width):
        middle = "0" * index + "1" + "0" * (width - index - 1)
        yield "0" * width, middle, "x" * width
        yield middle, "0" * width, middle
        yield middle, middle, "x" * width
        yield "0" * width, "1" * width, middle.replace("0", "x")
    rng = Random(width)
    for alphabet in ("01", "01x"):
        for _ in range(256):
            yield tuple("".join(rng.choices(alphabet, k=width)) for _ in range(3))


def gpio():
    """Observe access, error and data pins on both sides of each rising edge."""
    rng = Random(92)
    pins = 0
    for cycle in range(320):
        rst = int(cycle in (0, 71, 174, 253))
        active = int(cycle % 5 != 2)
        enable = int(cycle % 3 != 0)
        write = int(cycle % 6 < 4)
        address = (0, 0, 4, 8)[(cycle // 5) % 4]
        strobe = cycle % 16 if write or cycle % 4 == 0 else 0
        if cycle < 65:
            # Every strobe occurs with and without a write, including the
            # same data written again on the next edge.
            active = enable = 1
            write = int((cycle - 1) % 4 < 2)
            address = 0
            strobe = ((cycle - 1) // 4) & 15 if write else 0
        data = pins if cycle % 4 == 2 else rng.getrandbits(32)
        external = rng.getrandbits(32)
        inputs = dict(rst=rst, psel=active, penable=enable, pwrite=write, paddr=address,
                      pwdata=data, pstrb=strobe, pprot=cycle & 7, gpio_in=external)
        access = active and enable
        legal = address == 0 if write else address in (0, 4) and strobe == 0

        def observe():
            read = (pins if address == 0 else external) if access and legal and not write else 0
            return dict(pready=1, pslverr=int(access and not legal), prdata=read, gpio_out=pins)

        before = observe() if cycle else None
        if rst:
            pins = 0
        elif access and write and legal:
            previous = bytearray(pins.to_bytes(4, "little"))
            for lane, value in enumerate(data.to_bytes(4, "little")):
                if strobe & (1 << lane):
                    previous[lane] = value
            pins = int.from_bytes(previous, "little")
        row = dict(inputs=inputs, expect=observe())
        if before:
            row["before"] = before
        yield row


def view():
    """Exhaust all a, b, sign, offset, patch; offsets beyond 5 must not wrap."""
    for a, b, sign, offset, patch in product(range(16), range(16), range(2), range(16), range(8)):
        x, y = (v - 16 if sign and v >= 8 else v for v in (a, b))
        scaled = (x * y // 2) % 256
        valid = int(offset <= 5)
        old = (scaled >> offset) % 8 if valid else 0
        updated = scaled + ((patch - old) << offset) if valid else scaled
        inputs = dict(a=a, b=b, signed_mode=sign, offset=offset, patch=patch)
        yield dict(inputs=inputs, expect=dict(valid=valid, old_field=old, updated=updated))


def pick():
    rng = Random(920)
    for i in range(1024):
        a, b, m = (rng.randrange(256) for _ in range(3))
        if i < 256:
            b = a
        if 256 <= i < 512:
            m = 0
        if 512 <= i < 540:
            a, b, m = 0, 1 << (i % 8), 255
        if i == 540:
            a = b = 0
        winners = [1 << bit for bit in range(8)
                   if (b if m & (1 << bit) else a) & (1 << bit)]
        outputs = dict(selected=winners[0] if winners else 0, valid=int(bool(winners)),
                       multiple=int(len(winners) > 1), changed=int(sum(winners) != a))
        yield dict(inputs=dict(prior=a, replacement=b, mask=m), expect=outputs)
