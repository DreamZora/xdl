"""Ordered external reads for (35 x 27) by (27 x 5), before backpressure."""
from dataclasses import dataclass


Addresses = tuple[int | None, int | None, int | None, int | None]


@dataclass(frozen=True)
class Beat:
    mb: int
    nb: int
    k: int
    a: int
    b: int
    a_addr: Addresses
    b_addr: Addresses


def _column(m: int, k: int) -> int | None:
    if m >= 35:
        return None
    y, x = divmod(m, 7)
    dy, offset = divmod(k, 9)
    return ((y + dy) * 9 + x) * 3 + offset


def _pack(memory, addresses, poison):
    # Do not speculatively read a tail address, even if its data will be masked.
    return sum((poison if a is None else memory[a] & 255) << (8 * i)
               for i, a in enumerate(addresses))


def beats(case) -> list[Beat]:
    """Each accepted transfer supplies one K position to four rows and columns."""
    if len(case.pixels) != 189 or len(case.weights) != 135:
        raise ValueError("expected 7x9x3 NHWC activations and 5x3x3x3 OHWI weights")
    transfers = []
    for mb in range(9):
        for nb in range(2):
            for k in range(27):
                a_addr = tuple(_column(4 * mb + r, k) for r in range(4))
                b_addr = tuple(n * 27 + k if n < 5 else None for n in range(4 * nb, 4 * nb + 4))
                transfers.append(Beat(mb, nb, k, _pack(case.pixels, a_addr, 0xa5),
                                      _pack(case.weights, b_addr, 0x5a), a_addr, b_addr))
    return transfers
