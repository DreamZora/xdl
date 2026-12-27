"""Independent logical array and pin samples for a 256 x 16 test socket."""

from collections import Counter
import json


FAULT_ADDRESS = 173
FAULT_BIT = 11
FULL = 0xffff


def require(condition, why):
    if not condition:
        raise ValueError(why)


def word(address):
    return (0x9e37 * address + 0x5a91) & FULL


def image(flip=False):
    return [word(i) ^ (1 << FAULT_BIT if flip and i == FAULT_ADDRESS else 0) for i in range(256)]


def transactions():
    """Write masks are active high. All addresses and indices are zero-based."""
    def op(raddr=0, *, read=1, write=None, data=0, mask=FULL, reset=0):
        return dict(rst=reset, re=read, raddr=raddr, we=int(write is not None),
                    waddr=write or 0, wdata=data, mask=mask)

    yield "boot", op(FAULT_ADDRESS, write=FAULT_ADDRESS, reset=1)
    for i in range(256):
        yield "initial", op(i)
    yield "same", op(21, write=21, data=0xcafe)
    yield "next", op(21)
    yield "disabled", op(97, read=0, write=97, data=0xcafe, mask=0xff00)
    yield "partial", op(97)
    yield "all_masked", op(97, write=97, data=0, mask=0)
    for i in range(64):
        yield "different", op(255-i, write=i, data=i*257, mask=0x5555 if i%2 else 0xaaaa)
    # The last enabled write must survive the very next reset, which attempts
    # to overwrite the same location. Unwritten addresses must also survive.
    yield "pre_reset", op(255, write=255, data=0x194b)
    yield "reset", op(255, write=255, data=0x912e, reset=1)
    yield "reset", op(97, write=97, data=0x912e, reset=1, read=0)
    for i in reversed(range(256)):
        yield "retained", op(i)
    for i in range(256):
        yield "reload", op(i, read=0, write=i, data=word(i))
    # Touch all 4096 bit positions individually. A collision is followed by
    # another operation at the same address, then a separate read of that row.
    for i in range(256):
        for bit in range(16):
            yield "walk", op(i, write=i, data=FULL ^ word(i), mask=1 << bit)
        yield "inverted", op(i)
    yield "reset", op(0, write=0, reset=1)
    for i in range(256):
        yield "final", op((i*71 + 99) % 256)


def samples(new=False, flip=False):
    cells = image(flip)
    q = None
    for name, pins in transactions():
        previous = q
        if pins["rst"]:
            q = 0
        else:
            old = cells[pins["raddr"]]
            if pins["we"]:
                i = pins["waddr"]
                for bit in range(16):
                    b = 1 << bit
                    if pins["mask"] & b:
                        cells[i] = (cells[i] & ~b) | (pins["wdata"] & b)
            if pins["re"]:
                q = cells[pins["raddr"]] if new else old
        if name == "final":
            require(q == (FULL ^ word(pins["raddr"])), "bit walk did not invert a complete word")
        yield name, pins, previous, q


def prepare(work, new=False):
    counts = Counter()
    with (work/"stimulus.txt").open("w") as stim, (work/"checks.jsonl").open("w") as checks:
        for name, pins, before, after in samples(new):
            counts[name] += 1
            print(*(f"{x:x}" for x in pins.values()), file=stim)
            row = dict(inputs=pins, expect=dict(q=after))
            if before is not None:
                row["before"] = dict(q=before)
            print(json.dumps(row, separators=(",", ":")), file=checks)
    return dict(phases=dict(counts), cycles=counts.total(), observations=2*counts.total()-1)


def trace(new=False, flip=False):
    for step, (name, pins, before, after) in enumerate(samples(new, flip), 1):
        if before is not None:
            yield step, "P", name, before
        yield step, "S", name, after


def check(text, new=False, flip=False):
    """Check every sample even for a mutant. Report deltas from original inputs."""
    lines = iter(text.splitlines())
    errors = []
    for row, reference in zip(trace(new, flip), trace(new), strict=True):
        step, phase, name, actual = row
        line = next(lines, "")
        require(line == f"{step} {phase} {actual:016b}",
                f"{name} {step} {phase} expected {actual:016b}, got {line!r}")
        if reference[3] != actual:
            errors.append(dict(step=step, phase=phase, group=name,
                               expected=reference[3], actual=actual, xor=reference[3] ^ actual))
    require(list(lines) == [f"END {step}"], "truncated or extra rows")
    return dict(differences=len(errors), first=errors[0] if errors else None)
