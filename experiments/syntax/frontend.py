"""Identify the syntax from tokens, independent of the source file name."""

from .clocked import clocked
from .parser import Parser, tokenize
from .step import state, step


def equations(p):
    d = p.design
    d.variant = "next"
    while p.eat("next"):
        p.assign(d.updates, p.reg_types, "=")
    while p.eat("drive"):
        p.assign(d.drives, p.out_types, "=")


def domains(p):
    d = p.design
    seen = set()
    while p.eat("sync"):
        at = p.here
        name = p.name()
        if name not in d.domains or name in seen:
            at.error("E_DOMAIN", "expected one block per declared domain")
        seen.add(name)
        p.domain = name
        p.need("{")
        p.registers()
        p.synchronizers()
        p.bindings()
        equations(p)
        p.need("}")
    missing = d.domains.keys() - seen
    if missing:
        p.here.error("E_DOMAIN", f"missing sync blocks for {sorted(missing)}")
    p.resolve_levels()
    p.domain = None


def compile_source(text, params=None):
    p = Parser(text)
    try:
        p.header(params or {})
        if p.named:
            domains(p)
            return p.finish()
        if p.design.latch:
            p.design.variant = "next"
            p.bindings()
            while p.eat("follow"):
                p.assign(p.design.drives, p.out_types, "=")
            return p.finish()
        positional = p.here.text == "state"
        if positional:
            state(p)
        else:
            p.registers()
        p.bindings()
        if positional or (p.domain is None and p.here.text == "emit"):
            step(p)
        elif p.here.text in ("next", "drive"):
            equations(p)
        else:
            clocked(p)
        return p.finish()
    except ValueError as exc:
        if not hasattr(p, "design"):
            raise
        raise ValueError(f"{exc} in {p.design.name} {p.params}") from None
