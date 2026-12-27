"""R6c.4 shared-memory fixture for both RV32 cores. Addresses are absolute."""
from struct import pack

PROFILES = ("quiet", "race", "retry")
BASE = 0x80000000
HANDLER = BASE + 0x200
SIZE = 1024
CONTROL = 0x2000
DATA = 0x80004000
SRC = DATA + 0x40
DST = DATA + 0x200
LENGTH = 253
IRQ_COUNT = DATA + 0x3f0
ERROR_COUNT = DATA + 0x3f4
SCRATCH = DATA + 0x3f8
EXIT = DATA + 0x3fc
GUARD = 0x3cc3a55a


def data() -> bytes:
    """One KiB of RAM. Every copied byte changes and all source bytes differ."""
    words = [GUARD] * (SIZE // 4)
    start = (SRC - DATA) // 4
    words[start:start+64] = [0xc0804000 + i * 0x01010101 for i in range(64)]
    words[-4:] = [0] * 4
    return pack("<256I", *words)
