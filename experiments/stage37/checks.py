"""Pin oracles for the exact modes in the two retained designs."""

import json
from ..stage33a.physical import write_view

ADDER = [f"{pins.bit_count():02b}" for pins in range(8)]
IO = ["00000", "11111", "00000", "000zz", "00011", "00000", "111xx", "11111", "111zz"]
CLOCK = list("0101")
PARAMETERS = ["DATAMUX_MDDR", "DATAMUX_ODDR", "SD", "WCKMUX"]


def ram_word(pins):
    # A0, B0, C0, D0 and A1, B1, C1, D1 route to these destination bits.
    value = 0
    for source, destination in enumerate((3, 1, 2, 0, 5, 7, 4, 6)):
        value |= ((pins >> source) & 1) << destination
    return f"{value:08b}"


def check(expected, observed, *, known=None):
    if len(expected) != len(observed):
        raise ValueError("missing or extra samples")
    wrong = [i for i, (a, b) in enumerate(zip(expected, observed)) if a != b]
    if wrong and observed != known:
        i = wrong[0]
        raise ValueError(f"unexpected result at {i}: {expected[i]} != {observed[i]}")
    first = None
    if wrong:
        i = wrong[0]
        first = dict(index=i, expected=expected[i], observed=observed[i])
    return dict(samples=len(observed), mismatches=len(wrong), first=first, observed=observed)


def packed(work, bad_cell=None):
    # Two cascaded buffers provide a real internal net. RAMW is independent.
    ins = [p + side for side in "01" for p in "ABCD"]
    outs = [p + str(i) for p in ("WADO", "WDO") for i in range(4)]
    ports = {name: dict(direction="input" if name in ins or name == "CLKI" else "output",
                        bits=[i]) for i, name in enumerate(["CLKI", "CLKO", *ins, *outs], 1)}
    cells = dict(
        first=dict(type="DCCA", parameters={}, connections=dict(CLKI=[1], CLKO=[19])),
        second=dict(type="DCCA", parameters={}, connections=dict(CLKI=[19], CLKO=[2])),
        write=dict(type="TRELLIS_RAMW", parameters={},
                   connections={p: ports[p]["bits"] for p in ins + outs}),
    )
    if bad_cell:
        pin = {"first": "CE", "write": "WDO4"}[bad_cell]
        cells[bad_cell]["connections"][pin] = [20]
    top = dict(ports=ports, cells=cells)
    (work/"physical.json").write_text(json.dumps(dict(modules=dict(top=top))))
    return write_view(work)


def check_guards(work):
    rejected = []
    for bad in ("first", "write"):
        try:
            packed(work, bad)
        except ValueError as error:
            if str(error) != bad:
                raise
            rejected.append(bad)
        else:
            raise ValueError(f"unexpected acceptance: {bad}")
    if packed(work) != {"DCCA ungated": 2, "RAMW wiring": 1}:
        raise ValueError("unexpected adapter coverage")
    return rejected
