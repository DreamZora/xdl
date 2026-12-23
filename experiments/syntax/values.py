"""Typed, unsigned expression lowering for the syntax experiment.

An int is a compile-time natural. Only a wire or an assignment supplies
the type for a literal. A wire's kind is 'bit' or the width of a uint.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Token:
    text: str
    line: int
    column: int

    def error(self, code, message):
        raise ValueError(f"{self.line}:{self.column}: {code}: {message} (at {self.text!r})")


@dataclass(frozen=True)
class Wire:
    kind: int | str
    sv: str


def width(kind):
    return kind if isinstance(kind, int) else 1


def label(kind):
    return f"uint[{kind}]" if isinstance(kind, int) else kind


def natural(value, at):
    if not isinstance(value, int) or value < 0:
        at.error("E_CONST", "expected a nonnegative compile-time integer")
    return value


def fit(value, kind, at):
    if isinstance(value, int):
        if value.bit_length() > width(kind):
            at.error("E_RANGE", f"{value} does not fit {label(kind)}")
        return Wire(kind, f"{width(kind)}'d{value}")
    if value.kind != kind:
        at.error("E_TYPE", f"expected {label(kind)}, got {label(value.kind)}")
    return value


def pair(a, b, at, hint=None):
    kind = next((v.kind for v in (a, b) if isinstance(v, Wire)), hint)
    if kind is None:
        at.error("E_TYPE", "cannot infer the width of two untyped operands")
    return fit(a, kind, at), fit(b, kind, at)


def mux(cond, yes, no, at, hint=None):
    cond = fit(cond, "bit", at)
    yes, no = pair(yes, no, at, hint)
    return Wire(yes.kind, f"({cond.sv} ? {yes.sv} : {no.sv})")


def binary(op, a, b):
    symbol = op.text
    if symbol in ("+", "-", "*"):
        a, b = natural(a, op), natural(b, op)
        if symbol == "-":
            return natural(a - b, op)
        return a + b if symbol == "+" else a * b

    a, b = pair(a, b, op)
    if symbol in ("+%", "-%", "+&"):
        if a.kind == "bit":
            op.error("E_TYPE", "arithmetic requires uint operands")
        size = a.kind + int(symbol == "+&")
        # An explicit size cast prevents surrounding expressions changing the width.
        return Wire(size, f"{size}'({a.sv} {symbol[0]} {b.sv})")
    kind = a.kind if symbol in ("&", "|", "^") else "bit"
    return Wire(kind, f"({a.sv} {symbol} {b.sv})")


def builtin(fn, args):
    name = fn.text
    arity = {"bits": 1, "exact_div": 2, "cat": 2, "slice": 3, "bit_at": 2}
    if name not in arity or len(args) != arity[name]:
        fn.error("E_CALL", f"unknown function or incorrect argument count ({len(args)})")
    a = args[0]
    if name == "bits":
        return max(1, natural(a, fn).bit_length())
    if name == "exact_div":
        a, b = natural(a, fn), natural(args[1], fn)
        if not b or a % b:
            fn.error("E_DIV", f"expected exact division, got {a} / {b}")
        return a // b
    if not isinstance(a, Wire):
        fn.error("E_TYPE", "expected hardware data")
    if name == "cat":
        b = args[1]
        if not isinstance(b, Wire):
            fn.error("E_TYPE", "expected hardware data")
        return Wire(width(a.kind) + width(b.kind), f"{{{a.sv}, {b.sv}}}")
    hi, lo = natural(args[1], fn), natural(args[-1], fn)
    if not lo <= hi < width(a.kind):
        fn.error("E_RANGE", f"invalid slice [{hi}:{lo}] of {label(a.kind)}")
    size = hi - lo + 1
    return Wire("bit" if name == "bit_at" else size, f"{size}'({a.sv} >> {lo})")
