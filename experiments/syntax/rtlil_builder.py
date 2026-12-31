"""Small RTLIL primitives shared by expression and state lowering."""

from typing import NamedTuple

from .ir import Expr


class Sig(NamedTuple):
    text: str
    width: int

    def __str__(self):
        return self.text


class Timing(NamedTuple):
    clock: Sig
    rising: bool
    reset: Sig | None
    active_high: bool
    asynchronous: bool


def const(value, width=1):
    return Sig(f"{width}'{int(value):0{width}b}", width)


def cat(high, low):
    return Sig(f"{{ {high} {low} }}", high.width + low.width)


BINARY = {
    "+%": "$add", "+&": "$add", "-%": "$sub", "&": "$and", "|": "$or", "^": "$xor",
    "==": "$eq", "!=": "$ne", "<": "$lt", "<=": "$le", ">": "$gt", ">=": "$ge",
}


class Builder:
    def __init__(self, symbol):
        self.lines = [f"module \\{symbol}"]
        self.signals: dict[str, Sig] = {}
        self.values: dict[Expr, Sig] = {}
        self.port = 0
        self.serial = 0

    def internal(self):
        self.serial += 1
        return f"$xumi${self.serial}"

    def wire(self, width, name=None, *, sync=False, direction=None):
        # User-visible names get RTLIL's leading backslash, including names
        # that happen to be Verilog keywords. '$' is reserved for generated IDs.
        wire = Sig(self.internal() if name is None else "\\" + name.replace(".", "$"), width)
        if name is not None:
            self.signals[name] = wire
        if sync:
            self.lines.append('  attribute \\ASYNC_REG "TRUE"')
        port = ""
        if direction:
            self.port += 1
            port = f"{direction} {self.port} "
        self.lines.append(f"  wire width {width} {port}{wire}")
        return wire

    def ref(self, name):
        return self.signals[name]

    def expr(self, node):
        return self.values[node]

    def connect(self, output, value):
        self.lines.append(f"  connect {output} {value}")

    def cell(self, kind, params, pins, *, name=None):
        ident = self.internal() if name is None else "\\" + name
        self.lines.append(f"  cell {kind} {ident}")
        for key, value in params.items():
            self.lines.append(f"    parameter \\{key} {value}")
        for key, value in pins.items():
            self.lines.append(f"    connect \\{key} {value}")
        self.lines.append("  end")

    def binary(self, op, a, b, width=None):
        y = self.wire(width or a.width)
        self.cell(op, dict(A_SIGNED=0, B_SIGNED=0, A_WIDTH=a.width, B_WIDTH=b.width,
                           Y_WIDTH=y.width), dict(A=a, B=b, Y=y))
        return y

    def invert(self, a):
        y = self.wire(a.width)
        self.cell("$not", dict(A_SIGNED=0, A_WIDTH=a.width, Y_WIDTH=a.width), dict(A=a, Y=y))
        return y

    def mux(self, cond, yes, no):
        y = self.wire(yes.width)
        self.cell("$mux", dict(WIDTH=y.width), dict(S=cond, A=no, B=yes, Y=y))
        return y

    def part(self, value, low, width):
        if low == 0 and width == value.width:
            return value
        # A range in an RTLIL SigSpec must select a wire. Nested slices,
        # constants and concatenations need an intervening wire.
        if " " in value.text or value.text[0] not in ("\\", "$"):
            base = self.wire(value.width)
            self.connect(base, value)
            value = base
        return Sig(f"{value} [{low+width-1}:{low}]", width)

    def ff(self, q, d, timing, initial=0):
        kind = "$dff"
        params = dict(WIDTH=q.width, CLK_POLARITY=const(timing.rising))
        pins = dict(CLK=timing.clock, D=d, Q=q)
        if timing.reset is not None:
            kind, pin = ("$adff", "ARST") if timing.asynchronous else ("$sdff", "SRST")
            pins[pin] = timing.reset
            params[pin + "_POLARITY"] = const(timing.active_high)
            params[pin + "_VALUE"] = const(initial, q.width)
        self.cell(kind, params, pins)

    def lower(self, node):
        """The caller walks Design.nodes() in dependency order, once per node."""
        op = node.op
        if op == "ref":
            return self.ref(node.value)
        if op == "const":
            return const(node.value, node.width)
        args = [self.values[arg] for arg in node.args]
        if op in BINARY:
            return self.binary(BINARY[op], *args, width=node.width)
        if op == "!":
            return self.invert(*args)
        if op == "mux":
            return self.mux(*args)
        if op == "cat":
            return cat(*args)
        if op in ("slice", "bit_at"):
            return self.part(*args, node.value, node.width)
        node.at.error("E_TARGET", f"unsupported RTLIL operation {op}")
