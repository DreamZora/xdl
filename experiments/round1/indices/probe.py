"""Column probes with identical input, register and output widths."""
from .layout import Index, View, pack


def lanes(first):
    view = View("data", (2, 3), 5, first)
    return [pack([view.at(row, col) for row in range(2)]) for col in range(3)]


def column(mode, first="lsb"):
    columns = lanes(first)
    if mode == "static":
        return columns[0]
    if mode == "dynamic":
        return " ".join(Index("sel", 2).chain(columns, default="0"))
    raise ValueError(mode)


def source(mode):
    if mode == "tree":
        body = Index("sel", 2).tree("read", lanes("lsb") + ["0"])
        body.append("next held = read_0_3")
    else:
        body = ["next held = " + column(mode)]
    logic = "\n        ".join(body)
    return f"""module Column(
    in clk: clock, in rst: bit, in data: uint[30], in sel: uint[2],
    out q: uint[10]
) {{
    sync rising(clk) reset high(rst) {{
        reg held: uint[10] = 0
        {logic}
        drive q = held
    }}
}}
"""


def vectors(mode):
    yield dict(rst=1, data=(1<<30)-1, sel=1), dict(q=0), dict(q=0)
    last = 0
    for bit in range(30):
        # Deliberately independent of the coordinate flattener and concatenation.
        slot, weight = divmod(bit, 5)
        for sel in range(4):
            address = 0 if mode == "static" else sel
            q = (1 << (weight + (5 if slot >= 3 else 0))) if slot % 3 == address else 0
            yield dict(rst=0, data=1 << bit, sel=sel), dict(q=q), dict(q=last)
            last = q


def faults():
    expr = column("dynamic")
    return {
        "reversed": ("Column.xdl", expr, column("dynamic", "msb"), (2, "after", "q", 1, 0)),
        "alias": ("Column.xdl", expr, expr[:-1] + column("static"), (5, "after", "q", 0, 1)),
    }
