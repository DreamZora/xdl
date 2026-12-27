"""Bit-position reference for alignment, signed division reference for packet assembly."""

from collections import Counter
from random import Random

from ..stage39c import Design, require


def design(kind, width):
    if kind == "a":
        return Design("Align", "", dict(rst=1, take=1, right=1, data_in=width, distance=5),
                      dict(value=width), "data_in", "value")
    return Design("Record", "", dict(rst=1, valid=1, reading=width, distance=5, half=1,
                                     invert=1, label=3), dict(done=1, packet=width+9), "reading", "packet")


def inputs(kind, width):
    rng = Random(48000+width)
    d = design(kind, width)
    idle = dict.fromkeys(d.inputs, 0)
    yield idle | dict(rst=1)
    sign = 2**(width-1)
    for n in range(1024):
        distance = (13*n) % 32
        if kind == "a":
            directed = (1, sign, sign+1, 2*sign-1, 0, sign-1)
            variant = n//64
            word = directed[variant] if variant < len(directed) else rng.randrange(2*sign)
            yield dict(rst=0, take=1, right=(n//32) % 2, distance=distance, data_in=word)
        else:
            low = rng.randrange(sign)
            yield dict(rst=0, valid=1, distance=distance, half=0, label=(n//32) % 8,
                       invert=(n//256) % 2, reading=low+(n//512)*sign)
    for n in range(253):
        row = {pin: rng.getrandbits(w) for pin, w in d.inputs.items()}
        # Drain the last directed item, then interrupt a known nonzero item.
        row["rst"] = int(n in (1, 87, 171, 172))
        if n == 0:
            if kind == "a":
                row.update(take=1, distance=0, data_in=1)
            else:
                row.update(valid=1, reading=sign, half=1)
        yield row
    yield idle
    yield idle


def aligned(word, distance, right, width):
    """Select the source position separately for every destination bit."""
    result = 0
    for dest in range(width):
        src = dest+distance if right else dest-distance
        if 0 <= src < width and word//(2**src) % 2:
            result += 2**dest
    return result


def packet(pins, width):
    modulus = 2**width
    value = pins["reading"]
    signed = value if value < modulus//2 else value-modulus
    divisor = 2 if pins["half"] else 2**pins["distance"]
    payload = (signed//divisor) % modulus
    if pins["invert"]:
        payload = modulus-1-payload
    return (64+8+1)*pins["label"]*modulus+payload


def vectors(kind, width):
    rows, counts, seen = [], Counter(), set()
    held, previous = 0, None
    for pins in inputs(kind, width):
        k = pins["distance"]
        if kind == "a":
            if pins["rst"]:
                counts["reset_nonzero"] += held != 0
                held = 0
            elif pins["take"]:
                seen.add((k, pins["right"]))
                held = aligned(pins["data_in"], k, pins["right"], width)
            else:
                counts["hold_nonzero"] += held != 0
            out = dict(value=held)
        else:
            out = dict(done=0, packet=0)
            if pins["rst"]:
                counts["cleared"] += previous is not None
                previous = None
            else:
                if previous is not None:
                    out = dict(done=1, packet=packet(previous, width))
                    counts["adjacent"] += previous["distance"] != k
                    counts["gap"] += not pins["valid"]
                    if previous["half"]:
                        counts["fixed"] += 1
                    else:
                        seen.add((previous["distance"], previous["label"], previous["invert"],
                                  previous["reading"] >= 2**(width-1)))
                previous = pins if pins["valid"] else None
        row = dict(inputs=pins, expect=out)
        if rows:
            row["before"] = rows[-1]["expect"]
        rows.append(row)
    counts["bins"] = len(seen)
    require(counts["bins"] == (64 if kind == "a" else 1024), "incomplete directed coverage")
    require(min(counts.values()) > 0 and len(rows) == 1280 and previous is None, counts)
    return rows, counts


def corrupt(kind, rows):
    """Mutate only the stimulus wires. Keep every original expected sample."""
    faults = {"high": lambda p, _: dict(distance=p["distance"] % 16)}
    if kind == "a":
        faults["direction"] = lambda p, _: dict(right=0)
    else:
        faults["label"] = lambda p, _: dict(label=p["label"] & 6)
        faults["late"] = lambda p, nxt: dict(distance=nxt["distance"])
    for name, mutate in faults.items():
        yield name, [r | dict(inputs=r["inputs"] | mutate(r["inputs"], nxt["inputs"]))
                     for r, nxt in zip(rows, rows[1:]+[rows[-1]], strict=True)]


def original(kind, rows, width):
    """Expected observations before the requested edit, shared by both forms."""
    held = 0
    prev = None
    template = []
    for row in rows:
        ins = row["inputs"]
        if kind == "a":
            if ins["rst"]:
                held = 0
            elif ins["take"]:
                held = aligned(ins["data_in"], ins["distance"] % 8, 0, width)
            out = dict(value=held)
        else:
            out = dict(done=0, packet=0)
            if ins["rst"]:
                prev = None
            else:
                if prev:
                    out = dict(done=1, packet=packet(prev | dict(half=1, invert=0), width))
                prev = ins if ins["valid"] else None
        step = dict(inputs=ins, expect=out)
        if template:
            step["before"] = template[-1]["expect"]
        template.append(step)
    return template
