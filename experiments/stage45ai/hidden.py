"""Transaction-level references. No compiler, answer text or HDL in this module."""

from collections import Counter
from random import Random

from ..stage39c import Design, require


def design(kind, p):
    width = (p+1).bit_length()
    if kind == "a":
        return Design("DualFilter", "Qualifier",
                      dict(rst=1, en_a=1, raw_a=1, fast_a=1, en_b=1, raw_b=1, fast_b=1),
                      dict(a=1, event_a=1, pending_a=width, b=1, event_b=1,
                           pending_b=(p+2).bit_length()), "raw_a", "a")
    return Design("Charge", "", dict(rst=1, flush=1, valid=1, amount=width, rush=1,
                                     special=1, ticket=5),
                  dict(done=1, billed=width+1, tag=5, priority_seen=1), "amount", "billed")


def levels(p):
    def pins(level=1, fast=0, rst=0, en=1):
        return dict(en_a=en, en_b=en, raw_a=level, raw_b=level, fast_a=fast, fast_b=fast, rst=rst)

    yield pins(rst=1)
    for speed in (0, 1):
        for value in (1, 0):
            for _ in range(p+3):
                yield pins(value, speed)
    for _ in range(p):
        yield pins()
    yield pins(0, 1, en=0)
    yield pins(fast=1)
    yield pins(0)
    yield pins(rst=1)
    rng = Random(45610+p)
    for n in range(512):
        yield dict(rst=int(n % 137 == 0), **{key: rng.getrandbits(1) for key in pins() if key != "rst"})


def qualify(p, coverage):
    last = [0, 0]
    runs = [[], []]
    for n, pins in enumerate(levels(p)):
        out = {}
        for index, name in enumerate("ab"):
            hold, samples = p+index, runs[index]
            raw, fast = pins["raw_"+name], pins["fast_"+name]
            required = ((hold, hold+1), (3, hold-2))[fast][raw]
            pulse = 0
            if pins["rst"]:
                coverage["reset"] += bool(samples)
                last[index] = 0
                samples.clear()
            elif not pins["en_"+name]:
                coverage["pause"] += bool(samples)
            elif raw == last[index]:
                samples.clear()
            else:
                samples.append(n)
                if len(samples) >= required:
                    coverage[f"{name}{fast}{raw}"] += 1
                    coverage["late_switch"] += len(samples) > required
                    pulse, last[index] = 1, raw
                    samples.clear()
            out.update({name: last[index], "event_"+name: pulse, "pending_"+name: len(samples)})
        yield pins, out
    require(len(coverage) == 11 and min(coverage.values()) > 0, coverage)


def bill(p, coverage):
    rng = Random(45650+p)
    limit = 1 << (p+1).bit_length()
    due = None
    for n in range(512):
        pins = dict(rst=int(n % 149 == 0), flush=int(n % 37 == 0),
                    valid=int(n % 7 != 0 and n < 510), rush=n & 1, special=(n >> 1) & 1,
                    amount=limit-1 if n % 3 == 0 else rng.randrange(limit), ticket=n % 32)
        out = dict(done=0, billed=0, tag=0, priority_seen=0)
        if pins["rst"] or pins["flush"]:
            coverage["reset" if pins["rst"] else "cancel"] += due is not None
            due = None
        else:
            if due is not None:
                key = due["rush"], due["special"]
                fee = {(1, 1): p+1, (1, 0): p, (0, 1): p-1, (0, 0): 1}[key]
                price = due["amount"]+fee
                out = dict(done=1, billed=price, tag=due["ticket"], priority_seen=due["rush"])
                coverage[f"class{key[0]}{key[1]}"] += 1
                coverage["carry"] += price >= limit
                coverage["opposite"] += pins["rush"] != due["rush"]
            due = pins if pins["valid"] else None
        coverage["empty"] += not out["done"]
        yield pins, out
    require(not due and len(coverage) == 9 and min(coverage.values()) > 0, coverage)


def vectors(kind, p):
    counts = Counter()
    rows = []
    for ins, out in (qualify if kind == "a" else bill)(p, counts):
        row = dict(inputs=ins, expect=out)
        if rows:
            row["before"] = rows[-1]["expect"]
        rows.append(row)
    return rows, counts
