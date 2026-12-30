"""Integer histories and exhaustive priority masks, independent of the hardware graph."""
from random import Random


def smooth(width):
    rng = Random(158)
    maximum = (1 << width) - 1
    result = dict(latest=0, weighted=0)
    for i in range(257):
        pins = dict(rst=int(i % 67 == 0), sample=int(i % 5 != 3), clear=int(i % 17 == 8),
                    d=maximum if i <= 2 else rng.randint(0, maximum))
        row = dict(inputs=pins)
        if i:
            row["before"] = result
        if pins["rst"] or pins["clear"]:
            result = dict(latest=0, weighted=0)
        elif pins["sample"]:
            result = dict(latest=pins["d"], weighted=3 * pins["d"] + result["latest"])
        yield dict(row, expect=result)


def dispatch(width):
    for pending in range(1 << width):
        for allowed in range(1 << width):
            candidates = pending & allowed
            grant = candidates & -candidates
            yield dict(inputs=dict(pending=pending, allowed=allowed),
                       expect=dict(valid=int(grant != 0), grant=grant,
                                   blocked=int(bool(pending & ~allowed))))


def cases():
    for width in (1, 4, 9):
        yield ("smooth", width, dict(clk=1, rst=1, sample=1, clear=1, d=width),
               dict(latest=width, weighted=width + 2), list(smooth(width)))
    for width in (1, 3, 5):
        yield ("dispatch", width, dict(pending=width, allowed=width),
               dict(valid=1, grant=width, blocked=1), list(dispatch(width)))
