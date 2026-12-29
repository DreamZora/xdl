"""Reference the two scan pages as separate lists, with no hardware address encoding."""
from collections import Counter
from random import Random

from experiments.stage78lang import require, word


def ports(edited):
    width = 16 if edited else 8
    inputs = dict(cfg_clk=1, scan_clk=1, cfg_rst=1, scan_rst=1,
                  program_en=1, cfg_page=1, slot=3, correction=width,
                  fetch=1, scan_page=1, position=3)
    if edited:
        inputs.update(locked=1, reverse=1)
    return inputs, {"offset": width}


def stimulus(edited):
    width = 16 if edited else 8
    rng = Random(13272)
    row = dict.fromkeys(ports(edited)[0], 0)
    yield row.copy()

    def cycle(clocks, **pins):
        row.update(cfg_clk=0, scan_clk=0, program_en=1, fetch=1,
                   cfg_rst=0, scan_rst=0, correction=rng.getrandbits(width))
        if edited:
            row.update(locked=0, reverse=0)
        row.update(pins)
        yield row.copy()
        row.update(cfg_clk=int("w" in clocks), scan_clk=int("r" in clocks))
        yield row.copy()

    yield from cycle("wr", scan_rst=1, cfg_rst=1)
    yield from cycle("r")  # Unwritten slot: X, even after reset.
    for slot in range(8):
        yield from cycle("w", slot=slot, correction=(1 << width) - 1 - slot)

    # Same address, but one of the two accesses is suppressed on each pair of edges.
    yield from cycle("wr", slot=3, position=3, cfg_rst=1)
    yield from cycle("wr", fetch=0)
    yield from cycle("wr", scan_rst=1)
    yield from cycle("wr", program_en=0)
    if edited:
        yield from cycle("wr", locked=1, reverse=1, position=4)
        yield from cycle("r", position=3)

    for sequence in range(6):
        # Ownership moves only while neither side accesses the array.
        front = sequence % 2
        row.update(scan_page=front, cfg_page=1-front)
        yield from cycle("wr", program_en=0, fetch=0)
        for i in range(32):
            flags = dict(reverse=i % 2, locked=int(i % 7 == 1)) if edited else {}
            yield from cycle(rng.choice(["w", "r", "wr", "wr", ""]),
                             position=rng.randrange(8), slot=rng.randrange(8),
                             program_en=int(i % 5 != 2), fetch=int(i % 4 != 3),
                             cfg_rst=int(i == 15), scan_rst=int(i == 25), **flags)
            # Changing controls with clocks held high must not create another edge.
            row.update(scan_rst=1, cfg_rst=0, program_en=1, correction=0)
            yield row.copy()
        for slot in range(8):
            yield from cycle("wr", slot=slot, position=7-slot)
    for page in (0, 1):
        for pos in range(8):
            yield from cycle("r", scan_page=page, position=pos)
            if edited:
                yield from cycle("r", reverse=1)
    yield from cycle("r", scan_rst=1)


def vectors(edited):
    pages = [[None] * 8 for _ in range(2)]
    width = ports(edited)[1]["offset"]
    counts = Counter()
    offset = None
    rows = []
    for row in stimulus(edited):
        previous = rows[-1][0] if rows else row
        cfg = row["cfg_clk"] and not previous["cfg_clk"]
        scan = row["scan_clk"] and not previous["scan_clk"]
        write = cfg and row["program_en"] and not row["cfg_rst"] and not row.get("locked")
        read = scan and row["fetch"] and not row["scan_rst"]
        source = row["scan_page"]
        dest = row["cfg_page"]
        if read:
            table = pages[source]
            if row.get("reverse"):
                table = table[::-1]
            offset = table[row["position"]]
            counts["reads"] += 1
        elif scan and row["scan_rst"]:
            offset = 0
            counts["scan_resets"] += 1
        elif scan:
            counts["holds"] += 1
        if write:
            require(not read or source != dest, ("ownership", row))
            pages[dest][row["slot"]] = row["correction"]
            counts["write_bytes"] += width // 8
            counts["concurrent"] += int(bool(read))
        value = "x"*width if offset is None else word(offset, width)
        rows.append((row, dict(offset=value)))
    return rows, counts
