"""Public two-slot jobs and independent, deterministic target memory."""
from dataclasses import dataclass
from random import Random

from ..bytespec import BASE, SIZE, plan

SEED = 0x6C300
IMAGE = Random(SEED).randbytes(SIZE)


@dataclass(frozen=True)
class Job:
    name: str
    source: int
    dest: int
    length: int
    mode: str = "cross"
    # Global burst index within this command, followed by beat index.
    read_error: tuple[int, int] | None = None
    write_error: int | None = None
    cancel: str = ""

    def command(self):
        return BASE+self.source, BASE+self.dest, self.length

    def segments(self):
        return plan(*self.command())

    @property
    def fails(self):
        return self.read_error is not None or self.write_error is not None


JOBS = (
    # Two equal lengths reveal same-ID reorder only by payload or target history.
    Job("paired", 0x000, 0x2000, 32),
    Job("two_pages", 0xFFC, 0x2FF8, 59, "data_first"),
    Job("turnaround", 0x044, 0x2080, 43, "early"),
    Job("tail_one", 0x128, 0x2180, 33, "address_first"),
    Job("tail_two", 0x234, 0x2270, 14),
    Job("read_reject", 0x310, 0x2300, 85, read_error=(3, 1)),
    Job("recover_read", 0x350, 0x2300, 53),
    Job("early_read_error", 0x428, 0x2410, 48, "early", read_error=(0, 0)),
    Job("write_reject", 0x504, 0x2510, 91, write_error=3),
    Job("recover_write", 0x580, 0x2510, 80),
    Job("early_write_error", 0x604, 0x2600, 95, "early", write_error=0),
    Job("cancel_r", 0x700, 0x2700, 60, cancel="read"),
    Job("fresh_r", 0x780, 0x2700, 60),
    Job("cancel_w", 0x800, 0x2800, 64, "data_first", cancel="unaddressed"),
    Job("fresh_w", 0x880, 0x2800, 43),
    Job("cancel_partial", 0x900, 0x2900, 64, "address_first", cancel="partial"),
    Job("fresh_partial", 0x980, 0x2900, 47),
    Job("cancel_b", 0xA00, 0x2A00, 64, cancel="response"),
    Job("fresh_b", 0xA80, 0x2A00, 61),
    Job("long", 0x1040, 0x3040, 503, "mixed"),
)


def word(memory, address):
    n = address-BASE
    return int.from_bytes(memory[n:n+4], "little")
