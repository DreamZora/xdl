"""Independent rising-edge oracle for a RAM-backed admission filter."""

from collections import Counter
from itertools import product
from random import Random

INPUTS = dict(clk=1, rst=1, load=1, offer=1, ready=1, addr=2, entry=13, offset=4, key=3)
OUTPUTS = dict(word=13, field=3, valid=1, commit=1, count=8)


def request(addr, offset=0, key=0, *, rst=0, load=0, entry=0, offer=1, ready=1):
    return dict(rst=rst, load=load, offer=offer, ready=ready, addr=addr,
                entry=entry, offset=offset, key=key)


def stimuli():
    yield request(2, rst=1, load=1, entry=0x1FFF)
    for addr, entry in enumerate((0, 0x1555, 0x1A75, 0x00E2)):
        yield request(addr)
        yield request(addr, load=1, entry=entry)
    for addr, offset, key in product(range(4), range(16), range(8)):
        yield request(addr, offset, key)

    # Hold a matching request at the last complete field, then run through wrap.
    yield request(2, 10, 6, offer=0)
    for _ in range(3):
        yield request(2, 10, 6, ready=0)
    for _ in range(256):
        yield request(2, 10, 6)
    yield request(2, 10, 6, load=1, entry=0x0419)
    yield request(2, 10, 1, rst=1)
    for addr in range(4):
        yield request(addr)

    rng = Random(95)
    for cycle in range(512):
        yield request(rng.randrange(4), rng.randrange(16), rng.randrange(8),
                      rst=int(cycle in (123, 350)), load=int(rng.randrange(3) == 0),
                      entry=rng.randrange(8192), offer=rng.randrange(2), ready=rng.randrange(2))


def rows():
    # Only loaded words are observable; clearing visibility does not write RAM.
    loaded = {}
    count = 0
    for cycle, inputs in enumerate(stimuli()):
        addr, offset = inputs["addr"], inputs["offset"]

        def observe():
            word = loaded.get(addr, 0)
            bits = f"{word:013b}"[::-1][offset:offset + 3]
            valid = addr in loaded and len(bits) == 3
            field = int(bits[::-1], 2) if valid else 0
            commit = (not inputs["rst"] and not inputs["load"] and inputs["offer"]
                      and inputs["ready"] and valid and field == inputs["key"])
            return dict(word=word, field=field, valid=int(valid), commit=int(commit), count=count)

        row = dict(inputs=inputs)
        if cycle:
            row["before"] = observe()
        if inputs["rst"]:
            loaded.clear()
            count = 0
        elif inputs["load"]:
            loaded[addr] = inputs["entry"]
        else:
            count = (count + row["before"]["commit"]) % 256
        row["expect"] = observe()
        yield row


def coverage(samples):
    """Count active pre-edge probes; a zeroed invalid field must not admit key zero."""
    hits = Counter()
    for row in samples:
        if "before" not in row:
            continue
        pins, old, new = row["inputs"], row["before"], row["expect"]
        offset = pins["offset"]
        if pins["rst"]:
            hits["reset_loaded"] += old["valid"]
        elif pins["load"]:
            hits["overwrite"] += int(old["valid"] and old["word"] != new["word"])
        elif pins["offer"] and not pins["ready"]:
            hits["stall_match"] += int(old["valid"] and old["field"] == pins["key"])
        elif old["commit"]:
            hits["commit"] += 1
            hits["wrap"] += int(old["count"] == 255 and new["count"] == 0)
            hits["last_field"] += int(offset == 10)
            adjacent = (old["word"] >> (offset + 1)) & 7
            hits["misaligned_key"] += int(offset < 10 and adjacent != pins["key"])
        elif pins["offer"] and pins["ready"] and pins["key"] == 0 and offset > 10:
            if old["word"] >> offset:
                hits[f"partial_{offset}"] += 1
            elif offset >= 13 and old["word"]:
                hits["outside"] += 1
    return dict(hits)
