"""Identify the syntax from tokens, independent of the source file name."""

from .clocked import clocked
from .parser import Parser, tokenize


def equations(p):
    d = p.design
    d.variant = "next"
    while p.eat("next"):
        p.assign(d.updates, p.reg_types, "=")
    while p.eat("drive"):
        p.assign(d.drives, p.out_types, "=")


def compile_source(text, params=None):
    p = Parser(text)
    try:
        p.header(params or {})
        p.registers()
        p.bindings()
        if p.here.text in ("next", "drive"):
            equations(p)
        else:
            clocked(p)
        return p.finish()
    except ValueError as exc:
        if not hasattr(p, "design"):
            raise
        raise ValueError(f"{exc} in {p.design.name} {p.params}") from None
