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
