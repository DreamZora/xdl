"""Elaborate natural numbers and build typed hardware expressions."""

from typing import NamedTuple

from .ir import Expr, Token, label, width


class Integer(NamedTuple):
    """An unsized elaboration value retains its use site until contextual sizing."""

    value: int
    at: Token


def natural(value, at):
    if not isinstance(value, Integer) or value.value < 0:
        at.error("E_CONST", "expected a nonnegative compile-time integer")
    return value.value


def fit(value, kind, at):
    if isinstance(value, Integer):
        if value.value.bit_length() > width(kind):
            value.at.error("E_RANGE", f"{value.value} does not fit {label(kind)}")
        return Expr("const", kind, value.at, value=value.value)
    if value.kind != kind:
        at.error("E_TYPE", f"expected {label(kind)}, got {label(value.kind)}")
    return value


def pair(a, b, at, hint=None):
    kind = next((v.kind for v in (a, b) if isinstance(v, Expr)), hint)
    if kind is None:
        at.error("E_TYPE", "cannot infer the width of two untyped operands")
    return fit(a, kind, at), fit(b, kind, at)


def mux(cond, yes, no, at, hint=None):
    cond = fit(cond, "bit", at)
    yes, no = pair(yes, no, at, hint)
    return Expr("mux", yes.kind, at, (cond, yes, no))


def divide(op, a, b):
    a, b = natural(a, a.at), natural(b, b.at)
    if not b:
        op.error("E_DIV", f"division by zero: {a} / {b}")
    quotient, remainder = divmod(a, b)
    if remainder:
        if op.text in ("/", "exact_div"):
            op.error("E_DIV", f"expected exact division, got {a} / {b}")
        if op.text == "$ceil_div":
            quotient += 1
    return Integer(quotient, op)


def binary(op, a, b):
    symbol = op.text
    if symbol == "/":
        return divide(op, a, b)
    if symbol in ("+", "-", "*"):
        a, b = natural(a, op), natural(b, op)
        if symbol == "-":
            if b > a:
                op.error("E_CONST", "expected a nonnegative compile-time integer")
            return Integer(a - b, op)
        return Integer(a + b if symbol == "+" else a * b, op)

    a, b = pair(a, b, op)
    if symbol in ("+%", "-%", "+&"):
        if a.kind == "bit":
            op.error("E_TYPE", "arithmetic requires uint operands")
        kind = a.width + int(symbol == "+&")
    else:
        kind = a.kind if symbol in ("&", "|", "^") else "bit"
    return Expr(symbol, kind, op, (a, b))


ARITY = {
    "bits": 1, "$bits": 1, "$uint_bits": 1, "exact_div": 2, "$floor_div": 2, "$ceil_div": 2,
    "cat": 2, "slice": 3, "bit_at": 2,
}


def builtin(fn, args):
    name = fn.text
    if len(args) != ARITY.get(name):
        fn.error("E_CALL", f"unknown function or incorrect argument count ({len(args)})")
    a = args[0]
    if name in ("bits", "$bits", "$uint_bits"):
        return Integer(max(1, natural(a, fn).bit_length()), fn)
    if name in ("exact_div", "$floor_div", "$ceil_div"):
        return divide(fn, a, args[1])
    if not isinstance(a, Expr):
        fn.error("E_TYPE", "expected hardware data")
    if name == "cat":
        b = args[1]
        if not isinstance(b, Expr):
            fn.error("E_TYPE", "expected hardware data")
        return Expr("cat", a.width + b.width, fn, (a, b))
    hi, lo = natural(args[1], fn), natural(args[-1], fn)
    if not lo <= hi < a.width:
        fn.error("E_RANGE", f"invalid slice [{hi}:{lo}] of {label(a.kind)}")
    return Expr(name, "bit" if name == "bit_at" else hi - lo + 1, fn, (a,), lo)
