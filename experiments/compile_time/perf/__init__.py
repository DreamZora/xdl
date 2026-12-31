"""Old and new spellings of a shared four-shape register array."""
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOP, LEAF = "array.xum", "slot.xum"


def vectors(n, mode, count=4):
    """Round by counting complete groups and any nonempty tail, then update each byte."""
    tags = bytearray(64)
    steps = []
    for i in range(16):
        pins = dict(enable=int(i % 4 != 2), data=(i * 43 + 253) % 256, rst=int(i in (0, 7, 10)))
        row = dict(inputs=pins)
        if i:
            row["before"] = dict(tags=int.from_bytes(tags, "little"))
        if pins["rst"]:
            tags = bytearray(64)
        elif pins["enable"]:
            for lane in range(64):
                groups, rem = divmod(n + lane % count, 4)
                extra = int(mode == "up" and rem != 0)
                tags[lane] = (pins["data"] + lane + groups + extra) % 256
        row["expect"] = dict(tags=int.from_bytes(tags, "little"))
        steps.append(row)
    return steps


def cases(modern):
    leaf = (HERE / ("derived" if modern else "") / LEAF).read_text()
    top = (HERE / TOP).read_text()
    down = leaf.replace("$ceil_div", "$floor_div")
    expr, division = ("$ceil_div(value, stride)", "value / stride") if modern else (
        "$ceil_div(N, 4)", "N / 4")
    broken = leaf.replace(expr, division)
    for name, n, source in (
        ("open", 4, leaf), ("repeat", 4, leaf), ("parameter", 12, leaf),
        ("round_down", 12, down), ("bad_divisor", 12, broken),
        ("shift_fault", 4, "// source moved\n"+broken), ("override", 12, down),
        ("repair", 12, down), ("restore", 4, leaf),
    ):
        caller = top
        if name == "override":
            caller = top.replace("slot[N =", "slot[DELTA = 1, N =")
        step = dict(name=name, files={TOP: caller, LEAF: source}, params={"N": n},
                    top=TOP, dependency=LEAF, children=64,
                    rows=vectors(n, "down" if source == down else "up"))
        if name == "parameter":
            step["rebuilt"] = ("slot", "array")
        if name in ("bad_divisor", "shift_fault", "override"):
            step.update(error="E_PARAM" if name == "override" else "E_DIV", primary=LEAF)
        yield step
