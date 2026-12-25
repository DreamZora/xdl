"""Small independent oracle for sum.S, deliberately not a RISC-V decoder."""

from dataclasses import dataclass, replace
from itertools import zip_longest
from struct import pack

BASE = 0x80000000
STOP = BASE + 40
SIZE = 4096
DATA = BASE + 256
EXIT = DATA + 8

# Audited words from the linked file, including the unexecuted stop loop.
WORDS = (
    0x800002B7, 0x00500313, 0x00000393, 0x006383B3, 0xFFF30313, 0xFE031CE3,
    0x1072A023, 0x1002AE03, 0xFF2E0E93, 0x11D2A423, 0x0000006F,
)
INITIAL = pack("<11I", *WORDS).ljust(256, b"\0") + pack(
    "<4I", 0xDEADBEEF, 0x55AA55AA, 0, 0xAA55AA55,
)
FINAL = (INITIAL[:256] + pack("<4I", 15, 0x55AA55AA, 1, 0xAA55AA55)).ljust(SIZE, b"\0")


@dataclass(frozen=True)
class Commit:
    order: int
    pc: int
    insn: int
    next_pc: int
    write: tuple[int, int] | None = None
    # Direction, byte address, byte-enable mask, active data
    memory: tuple[str, int, int, int] | None = None


def expected() -> list[Commit]:
    path = [0, 1, 2] + [3, 4, 5] * 5 + [6, 7, 8, 9]
    writes = [(5, BASE), (6, 5), (7, 0)]
    for total, remaining in zip((5, 9, 12, 14, 15), range(4, -1, -1)):
        writes.extend([(7, total), (6, remaining), None])
    writes.extend([None, (28, 15), (29, 1), None])
    accesses = {6: ("W", DATA, 15, 15), 7: ("R", DATA, 15, 15), 9: ("W", EXIT, 15, 1)}
    return [
        Commit(i, BASE + 4 * word, WORDS[word], BASE + 4 * following, writes[i],
               accesses.get(word))
        for i, (word, following) in enumerate(zip(path, path[1:] + [10]))
    ]


class Divergence(ValueError):
    def __init__(self, index, want, got):
        self.index = index
        super().__init__(f"commit {index}: expected {want}, got {got}")


def compare(reference: list[Commit], result: list[Commit]) -> None:
    for i, (want, got) in enumerate(zip_longest(reference, result)):
        if want != got:
            raise Divergence(i, want, got)


def inject(reference: list[Commit], result: list[Commit]) -> dict[str, int]:
    """Negative controls applied only after the original trace matches."""
    compare(reference, result)
    corrupted = result.copy()
    corrupted[3] = replace(result[3], write=(7, 4))
    controls = (
        ("writeback", 3, corrupted),
        ("duplicate", 4, result[:4] + result[3:]),
        ("missing", 18, result[:18] + result[19:]),
    )
    detected = {}
    for name, index, trace in controls:
        try:
            compare(reference, trace)
        except Divergence as exc:
            if exc.index != index:
                raise
            detected[name] = exc.index
        else:
            raise ValueError(f"missed negative control {name}")
    return detected
