"""Identify the syntax from tokens, independent of the source file name."""

from . import channels
from .clocked import clocked
from .instances import parse_instance
from .memory import declarations, read_port, writes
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
    channels.declarations(p)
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
        yield from bindings(p)
        channels.endpoints(p)
        equations(p)
        p.need("}")
    missing = d.domains.keys() - seen
    if missing:
        p.here.error("E_DOMAIN", f"missing sync blocks for {sorted(missing)}")
    for ch in d.channels.values():
        if ch.offer is None or ch.accept is None:
            ch.at.error("E_CHANNEL", "expected one send and one accept per channel")
    p.resolve_levels()
    p.domain = None


def compile_source(text, params=None):
    p = Parser(text)
    try:
        p.header(params or {})
        # Standalone compilation rejects instances before requesting a signature.
        for _ in body(p):
            raise AssertionError("unexpected instance request")
        return p.design
    except ValueError as exc:
        if not hasattr(p, "design"):
            raise
        raise ValueError(f"{exc} in {p.design.name} {p.params}") from None


def bindings(p):
    declarations(p)
    p.bindings()
    while p.here.text in ("inst", "port"):
        if p.eat("inst"):
            yield from parse_instance(p)
        else:
            p.need("port")
            read_port(p)
        p.bindings()
    writes(p)


def body(p):
    """Suspend at each instance until the project supplies its checked signature."""
    if p.named:
        yield from domains(p)
        return p.finish()
    if p.design.latch:
        p.design.variant = "next"
        yield from bindings(p)
        while p.eat("follow"):
            p.assign(p.design.drives, p.out_types, "=")
        return p.finish()
    positional = p.here.text == "state"
    if positional:
        state(p)
    else:
        p.registers()
    yield from bindings(p)
    if positional or (p.domain is None and p.here.text == "emit"):
        step(p)
    elif p.here.text in ("next", "drive"):
        equations(p)
    else:
        clocked(p)
    return p.finish()
