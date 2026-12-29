"""Expected pins from shift history or integer address arithmetic."""
from itertools import product


def axes(width, delayed):
    inputs = dict(clk=1, rst=1, pan=width, tilt=width, launch=1)
    outputs = dict(pan_cmd=width, tilt_cmd=width, execute=1)
    rows = []
    history = []
    for cycle in range(257):
        pins = dict(rst=int(cycle in (0, 42, 43, 182)), pan=(37*cycle) % (1 << width),
                    tilt=(13*cycle+7) % (1 << width), launch=int(cycle % 3 != 0))
        if pins["rst"]:
            history.clear()
        else:
            history.append(pins)
        last = history[-1] if history else {}
        lag = 2 if delayed else 1
        value = history[-lag]["pan"] if len(history) >= lag else 0
        after = dict(pan_cmd=value, tilt_cmd=last.get("tilt", 0), execute=last.get("launch", 0))
        row = dict(inputs=pins, expect=after)
        if rows:
            row["before"] = rows[-1]["expect"]
        rows.append(row)
    return "axis_pair", inputs, outputs, rows


def addresses(swapped):
    inputs = dict(east=3, west=3, use_east=1, offset=3)
    rows = []
    for e, w, side, bias in product(range(8), range(8), range(2), range(8)):
        table = (e, w) if swapped else (w, e)
        pins = dict(east=e, west=w, use_east=side, offset=bias)
        rows.append(dict(inputs=pins, expect=dict(address=(table[side]+bias) % 8)))
    return "redirect", inputs, dict(address=3), rows


def memory(depth):
    width = (depth - 1).bit_length()
    inputs = dict(clk=1, rst=1, re=1, raddr=width, we=1, waddr=width, wdata=8, mask=8)
    cells = [None] * depth
    rows = []
    held = None

    def sample(rst, re, read, we, write, value, mask):
        nonlocal held
        pins = dict(rst=rst, re=re, raddr=read, we=we, waddr=write, wdata=value, mask=mask)
        row = dict(inputs=pins)
        if rows:
            row["before"] = dict(q=held)
        if rst:
            held = 0
        elif re:
            held = cells[read]
        if we and not rst:
            prior = 0 if mask == 255 else cells[write]
            cells[write] = (value & mask) | (prior & ~mask)
        row["expect"] = dict(q=held)
        rows.append(row)

    sample(1, 0, 0, 0, 0, 0, 0)
    for i in range(depth):
        sample(0, 0, 0, 1, i, 11*i + 9, 255)
    for i in range(depth):
        sample(0, 1, i, 1, i, 255, 0x55)
        sample(0, 0, i, 0, i, 0, 0)
        sample(0, 1, i, 0, i, 0, 0)
    sample(1, 1, 0, 1, 0, 0, 255)
    for i in range(depth):
        sample(0, 1, i, 0, 0, 0, 0)
    return "Ram", inputs, dict(q=8), rows
