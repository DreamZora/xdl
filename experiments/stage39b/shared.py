"""Shared logical test for independent device models."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from ..stage36a.oracle import FULL, require, word


HERE = Path(__file__).resolve().parent
DEPTHS = (8, 256, 512)
VARIANTS = ("default_sv", "default_il", "manual_sv", "forward_sv", "forward_il")


def design(depth, manual):
    template = HERE/("Manual.xdl" if manual else "Ram.xdl")
    return template.read_text().replace("D: pos = 256", f"D: pos = {depth}")


def transactions(depth):
    def op(address, *, read=1, write=None, data=0, mask=FULL, reset=0):
        return dict(rst=reset, re=read, raddr=address, we=int(write is not None),
                    waddr=write or 0, wdata=data, mask=mask)

    yield "boot", op(0, write=0, reset=1)
    for i in range(depth):
        yield "initial", op(i)
    for i in range(depth):
        # Alternate banks. Touch every row with a masked collision followed by
        # a write while the reader is stopped, then a separate read.
        a = (i >> 1) + (depth//2 if i & 1 else 0)
        mask = (0, FULL, 0xaaaa, 0x5555, 0xff00, 0xff, 0x0001, 0x8000)[i % 8]
        yield "collision", op(a, write=a, data=FULL ^ word(a), mask=mask)
        yield "hold", op(a, read=0, write=a, data=word(a) ^ 0x8135)
        yield "resume", op(a)
    for i in range(depth):
        yield "different", op(i ^ (depth//2), write=i, data=word(i) ^ FULL, mask=1 << (i % 16))
    yield "reset", op(0, write=0, reset=1)
    yield "reset", op(depth-1, read=0, write=depth-1, reset=1)
    for i in reversed(range(depth)):
        yield "retained", op(i)
    yield "drain", op(0, read=0)


def samples(depth):
    cells = [word(i) for i in range(depth)]
    state = None
    for group, pins in transactions(depth):
        before = state
        if pins["rst"]:
            state = dict(q=0, delayed=0)
        else:
            if pins["we"]:
                index = pins["waddr"]
                for i in range(16):
                    bit = 1 << i
                    if pins["mask"] & bit:
                        cells[index] = (cells[index] & ~bit) | (pins["wdata"] & bit)
            state = dict(q=cells[pins["raddr"]] if pins["re"] else before["q"], delayed=before["q"])
        yield group, pins, before, state


def prepare(work: Path, depth: int, manual: bool = False) -> dict:
    require(depth in (*DEPTHS, 16, 32), "unsupported test depth")
    (work/"Ram.xdl").write_text(design(depth, manual))
    (work/"data.hex").write_text("".join(f"{word(i):04x}\n" for i in range(depth)))
    bench = (HERE/"bench.sv").read_text().replace("ADDR_BITS", str((depth-1).bit_length()))
    (work/"bench.sv").write_text(bench)
    counts = Counter()
    with (work/"stimulus.txt").open("w") as stim, (work/"checks.jsonl").open("w") as checks:
        for group, pins, before, after in samples(depth):
            counts[group] += 1
            print(*(f"{x:x}" for x in pins.values()), file=stim)
            row = dict(inputs=pins, expect=after)
            if before is not None:
                row["before"] = before
            print(json.dumps(row, separators=(",", ":")), file=checks)
    return dict(cycles=counts.total(), phases=dict(counts), observations=2*counts.total()-1)


def check(trace: str, depth: int) -> dict:
    rows = iter(trace.splitlines())
    for step, (group, _, before, after) in enumerate(samples(depth), 1):
        for phase, pair in (("P", before), ("S", after)):
            if pair is None:
                continue
            expected = f"{step} {phase} {pair['q']:016b} {pair['delayed']:016b}"
            actual = next(rows, "")
            require(actual == expected, f"{group}: expected {expected}, got {actual!r}")
    require(list(rows) == [f"END {step}"], "missing or extra observations")
    return dict(cycles=step, observations=2*step-1, sha256=sha256(trace.encode()).hexdigest())
