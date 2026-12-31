"""Independent write schedule and fixed per-lane fault stimuli for the 46i pair."""
from pathlib import Path

from ..stage46i import LINE

HERE = Path(__file__).resolve().parent
ARCHIVE_REVISION = "4a6a5fd3258d1b008a7faad51e041c47dee3ea15421a9a76c650b461857b0ea5"


def operation(c, row):
    p = row["inputs"]
    if c == LINE:
        return p["advance"], p["column"], p["advance"] and p["replace"], p["column"], p["pixel"]
    return p["lookup"], p["destination"], p["patch"], p["slot"], p["path"]


def accepted(c, rows):
    for event, row in enumerate(rows, 1):
        pins = row["inputs"]
        _, _, write, address, data = operation(c, row)
        if write and address < c.depth and not pins["rst"]:
            yield [event, address, data, pins["mask"]]


def injections(c):
    """Commands substituted immediately before the storage pins, not the read bypass."""
    first = [0, 0xBAD & c.full, 0x555 & c.full]
    zero = 51 if c == LINE else 275
    return {
        "normal": {},
        "policy": {},
        "late": {3: None, 4: first},
        "swap_mask": {3: [0, first[1], first[2] ^ 3]},
        "extra_lane": {3: [0, first[1], first[2] | 2]},
        "swap_data": {3: [0, first[1] ^ 17, first[2]]},
        "drop": {6: None},
        "reset_write": {8: [c.low, 0, c.full]},
        "repeat": {9: [c.low, c.full, c.full]},
        "zero_mask": {zero: [c.low-1, (97*(c.low-1)) & c.full, 1]},
    }


def stimulus(c, rows, changes):
    """All arms use identical top-level stimulus. Only injected internal pins differ."""
    widths = c.ports[0]
    for event, row in enumerate(rows, 1):
        drive = "".join(f'{row["inputs"][k]:0{w}b}' for k, w in widths.items())
        address, data, mask = changes.get(event) or (0, 0, 0)
        yield f"{drive} {int(event in changes)} {mask << (address*c.width):x} {data:x}\n"
