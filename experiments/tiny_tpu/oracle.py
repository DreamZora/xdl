"""Signed integer matrix oracle. No RTL, NumPy or simulator dependencies."""
from __future__ import annotations

from dataclasses import dataclass
from random import Random

SEED = 20260701
ZERO = (0,) * 16
IDENTITY = tuple(int(i % 5 == 0) for i in range(16))


def multiply(a: tuple, b: tuple) -> tuple:
    """Row-major 4x4. Four INT8 products fit in a signed INT32."""
    return tuple(sum(a[4*r+k] * b[4*k+c] for k in range(4))
                 for r in range(4) for c in range(4))


def pack(matrix: tuple, width: int) -> int:
    bound = 1 << (width - 1)
    if len(matrix) != 16 or not all(-bound <= x < bound for x in matrix):
        raise ValueError(f"expected sixteen signed {width}-bit values")
    return sum((x % (2 * bound)) << (width * i) for i, x in enumerate(matrix))


def unpack(word: int, width: int) -> tuple:
    if not 0 <= word < 1 << (16 * width):
        raise ValueError("port width exceeded")
    sign = 1 << (width - 1)
    return tuple(((word >> (width * i)) % (2 * sign) ^ sign) - sign for i in range(16))


@dataclass(frozen=True)
class Sample:
    case: str
    cycle: int
    rst_n: int
    start: int
    a: tuple
    b: tuple
    done: int
    c: tuple

    def check(self, done: int, c: tuple) -> None:
        prefix = f"{self.case} t={self.cycle}"
        if done != self.done:
            raise AssertionError(f"{prefix} done expected={self.done} actual={done}")
        for idx, (expected, actual) in enumerate(zip(self.c, c, strict=True)):
            if actual != expected:
                raise AssertionError(f"{prefix} C[{idx//4}][{idx%4}] expected={expected} actual={actual}")


def cases():
    """Case name, A, B and last cycle before reset or next start."""
    yield "negate", tuple(-x for x in IDENTITY), tuple(range(1, 17)), 15
    yield "clear", ZERO, IDENTITY, 15
    yield "max", (-128,) * 16, (-128,) * 16, 15
    yield "min", (127,) * 16, (-128,) * 16, 15
    yield "cancel", (127, -127, 1, -1) * 4, (127,) * 16, 15
    for lane in range(16):
        one = tuple(-128 if i == lane else 0 for i in range(16))
        yield f"left{lane}", one, IDENTITY, 15
        yield f"right{lane}", IDENTITY, one, 15
    rng = Random(SEED)
    for i in range(18):
        a, b = (tuple(rng.randrange(-128, 128) for _ in range(16)) for _ in range(2))
        yield f"random{i}", a, b, {0: 3, 9: 14}.get(i, 15)


def trace():
    """Sample after each rising edge. Launch at t=0, vary inputs immediately."""
    old = ZERO
    yield Sample("reset", -1, 0, 0, ZERO, ZERO, 0, ZERO)
    for name, a, b, last in cases():
        result = multiply(a, b)
        for t in range(last + 1):
            # Four load cycles, four hops down and one output register.
            current = tuple(new if t >= 9 + i//4 + i%4 else old[i]
                            for i, new in enumerate(result))
            yield Sample(name, t, 1, int(t == 0), a if not t else ZERO,
                         b if not t else ZERO, int(t == 14), current)
        if last == 15:
            old = result
        else:
            old = ZERO
            yield Sample(name + "-reset", last + 1, 0, 0, ZERO, ZERO, 0, ZERO)
