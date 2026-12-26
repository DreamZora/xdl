"""A second R2 image with an explicit retirement path and independent data words."""

from struct import pack

from ..contract import BASE, DATA, EXIT, SIZE, Commit

# Assembled with the R0 linker script. The two branches target different stores.
WORDS = (
    0x80000FB7,  # lui  x31, 0x80000
    0x110F8F93,  # addi x31, x31, 272
    0x007F8013,  # addi x0, x31, 7
    0xFFF00F13,  # addi x30, x0, -1
    0x00200E93,  # addi x29, x0, 2
    0x01DF0E33,  # add  x28, x30, x29
    0xFFCFA823,  # sw   x28, -16(x31)
    0xFF4FA003,  # lw   x0,  -12(x31)
    0xFF0FAD83,  # lw   x27, -16(x31)
    0x01CD9463,  # bne  x27, x28, bad
    0x000D9463,  # bne  x27, x0, ok
    0xFFEFAA23,  # bad: sw x30, -12(x31)
    0xFFBFAC23,  # ok:  sw x27, -8(x31)
    0x000F9063,  # stop: bne x31, x0, stop
)
_TEXT = pack("<14I", *WORDS).ljust(DATA - BASE, b"\0")
IMAGE = (_TEXT + pack("<4I", 0xDEADBEEF, 0x55AA55AA, 0, 0xAA55AA55)).ljust(SIZE, b"\0")
FINAL = (_TEXT + pack("<4I", 1, 0x55AA55AA, 1, 0xAA55AA55)).ljust(SIZE, b"\0")


def expected() -> list[Commit]:
    # Key both maps by the word offset in the image, skipping the harmful store.
    path = [*range(11), 12, 13]
    writes = {0: (31, BASE), 1: (31, BASE + 272), 3: (30, 0xFFFFFFFF),
              4: (29, 2), 5: (28, 1), 8: (27, 1)}
    accesses = {6: ("W", DATA, 15, 1), 7: ("R", DATA + 4, 15, 0x55AA55AA),
                8: ("R", DATA, 15, 1), 12: ("W", EXIT, 15, 1)}
    return [
        Commit(i, BASE + 4 * word, WORDS[word], BASE + 4 * following,
               writes.get(word), accesses.get(word))
        for i, (word, following) in enumerate(zip(path, path[1:]))
    ]
