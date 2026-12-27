"""Store at most one unfinished byte per tag. No RAM model in the good oracle."""

from collections import Counter
import json
import random


def crc(word, poly=0x107):
    remainder = word << 8
    while remainder.bit_length() > 8:
        remainder ^= poly << (remainder.bit_length()-9)
    return remainder


def inputs():
    def pulse(tag, high, data, *, valid=1, cancel=0, rst=0):
        return dict(rst=rst, valid=valid, cancel=cancel, slot=tag, upper=high, octet=data)

    yield pulse(3, 1, 0xff, rst=1)
    yield pulse(3, 1, 0x12)
    yield pulse(3, 0, 0x34)
    yield pulse(3, 0, 0x78)                  # Already accepting another word of this tag.
    yield pulse(3, 1, 0x56)
    yield pulse(3, 1, 0x88, cancel=1)        # Cannot retract a completed packet.
    yield pulse(3, 0, 0x00)
    yield pulse(3, 0, 0x20)
    yield pulse(3, 1, 0x80, cancel=1)
    yield pulse(3, 1, 0xf1)
    yield pulse(3, 0, 0xab)
    yield pulse(3, 1, 0xff, rst=1)           # Suppress the next transmission.
    for upper in (0, 1):
        for index in range(16):
            yield pulse(index, upper, index)
            yield pulse(index, upper, 0x40 + index)
        for index in reversed(range(16)):
            yield pulse(index, 1-upper, 0x90 + index)
    yield pulse(0, 0, 0, valid=0)
    for tag in range(16):
        for lane in (0, 1):
            for bit in range(8):
                yield pulse(tag, 1-lane, 0)
                yield pulse(tag, lane, 1 << bit)
    rng = random.Random(39031)
    for _ in range(4096):
        yield pulse(rng.randrange(16), rng.randrange(2), rng.randrange(256),
                    valid=int(rng.randrange(6) != 0), cancel=int(rng.randrange(9) == 0),
                    rst=int(rng.randrange(197) == 0))
    yield pulse(0, 0, 0, valid=0)
    for index in range(16):
        yield pulse(index, 0, 0, valid=0, cancel=1)
    yield pulse(0, 0, 0, valid=0)


def rows(fault=None, counts=None):
    counts = Counter() if counts is None else counts
    partial = {}
    # Only the deliberate read_old error depends on stale bytes.
    if fault == "old":
        stale = [(0xc000+i*257).to_bytes(2, 'little') for i in range(16)]
    empty = dict(emit_valid=0, label=0, payload=0, check=0)
    pending, previous = empty, None
    streak = 0
    for pins in inputs():
        tag, high, octet = (pins[k] for k in ("slot", "upper", "octet"))
        out, pending = pending, empty
        if pins["rst"]:
            counts["reset"] += 1
            counts["flushed"] += len(partial)
            counts["suppressed"] += out["emit_valid"]
            partial.clear()
            out = empty
        elif pins["cancel"]:
            counts["cancelled"] += int(partial.pop(tag, None) is not None)
        elif pins["valid"]:
            counts["accepted"] += 1
            if fault == "old":
                old = stale[tag][high]
                pair = bytearray(stale[tag])
                pair[high] = octet
                stale[tag] = bytes(pair)
            if tag in partial and partial[tag][0] != high:
                other = partial.pop(tag)[1]
                last = old if fault == "old" else octet
                word = (last << 8 | other) if high else (other << 8 | last)
                pending = dict(emit_valid=1, label=tag, payload=word,
                               check=crc(word, 0x11d if fault == "poly" else 0x107))
                counts["last_high" if high else "last_low"] += 1
            else:
                counts["replaced"] += int(tag in partial)
                partial[tag] = high, octet
        counts["peak"] = max(counts["peak"], len(partial))
        counts["sent"] += out["emit_valid"]
        streak = streak+1 if out["emit_valid"] else 0
        counts["burst"] = max(counts["burst"], streak)
        row = dict(inputs=pins, expect=out)
        if previous is not None:
            row["before"] = previous
        yield row
        previous = out
    if (partial or pending != empty or counts["accepted"] !=
            2*(counts["sent"]+counts["suppressed"])+counts["replaced"]+counts["flushed"]+counts["cancelled"]):
        raise ValueError("unaccounted fragment or completion")


def prepare(work):
    counts = Counter()
    with (work/"stimulus.txt").open("w") as raw, (work/"checks.jsonl").open("w") as checks:
        for step, row in enumerate(rows(counts=counts), 1):
            print(*(f"{x:x}" for x in row["inputs"].values()), file=raw)
            print(json.dumps(row, separators=(",", ":")), file=checks)
    return dict(cycles=step, observations=2*step-1, **counts)
