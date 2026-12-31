"""Independent bit-level oracle for a registered, initialized 1R1W memory."""

from itertools import product
from pathlib import Path
from random import Random

HERE = Path(__file__).resolve().parent
SOCKET = HERE.parent / "stage36a"
CASES = tuple(product(("old", "new"), ("mask", "whole"), ("sv", "v", "rtlil", "gates")))


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def variant(mode, writes):
    src = (SOCKET/"Ram.xum").read_text()
    require(src.count("read_old(") == src.count("wdata, we, mask)") == 1, "wrong fixture")
    if writes == "whole":
        src = src.replace("wdata, we, mask)", "wdata, we)")
    return src.replace("read_old(", f"read_{mode}(")


def commands():
    def pins(raddr, address=None, data=0, mask=65535, reset=0, read=1):
        return dict(rst=reset, re=read, raddr=raddr, we=int(address is not None),
                    waddr=address or 0, wdata=data, mask=mask)

    yield pins(0, 0, reset=1)
    for i in range(256):
        yield pins(i)
    yield pins(255, 255, 0, 0x5555)
    yield pins(255)
    yield pins(255, 255, 0xFFFF, 0)
    yield pins(255, 255, 0xAAAA, 0xAAAA, read=0)
    yield pins(255)
    yield pins(0, 255, 0x3567)
    yield pins(255, 255, reset=1)
    yield pins(255)
    # Deterministic address, mask and collision coverage before the final scan.
    rng = Random(3603)
    for i in range(256):
        j = (i * 73) % 256
        yield pins(j, j, rng.randrange(65536), 1 << (i % 16))
        yield pins(j, 255-j, rng.randrange(65536), rng.randrange(65536), read=int(i % 9 != 0))
    yield pins(127, 127, reset=1, read=0)
    for i in reversed(range(256)):
        yield pins(i)


def expected(mode, writes):
    cells = [(0x9E37*i + 0x5A91) % 65536 for i in range(256)]
    q = None
    for command in commands():
        previous, r, w = q, command["raddr"], command["waddr"]
        if command["rst"]:
            q = 0
        else:
            word = cells[r]
            if command["we"]:
                mask = 65535 if writes == "whole" else command["mask"]
                cells[w] ^= (cells[w] ^ command["wdata"]) & mask
            if command["re"]:
                q = cells[r] if mode == "new" else word
        yield command, previous, q


def compare(text, mode, writes):
    lines = iter(text.splitlines())
    opposite = "new" if mode == "old" else "old"
    conflicts = []
    for cycle, (wanted, other) in enumerate(zip(expected(mode, writes), expected(opposite, writes), strict=True), 1):
        _, pre, post = wanted
        for side, value in (("P", pre), ("S", post)):
            if value is not None:
                got = next(lines, "")
                require(got == f"{cycle} {side} {value:016b}", f"{cycle} {side} expected {value:#06x}, got {got}")
        if other[2] != post:
            conflicts.append(dict(cycle=cycle, observed=post, opposite=other[2]))
    require(list(lines) == [f"END {cycle}"], "truncated or extra output")
    require(conflicts and conflicts[0]["cycle"] == 258, "no first collision")
    return dict(cycles=cycle, observed=2*cycle-1, differing_after=len(conflicts), first=conflicts[0])
