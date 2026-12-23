"""Guarded register writes and total combinational assignments."""

from .ir import Expr
from .values import mux


def statements(p, sequential, stop):
    types = p.reg_types if sequential else p.out_types
    result = {}
    while p.here.text != stop:
        at = p.here
        if not p.eat("if"):
            p.assign(result, types, "<-" if sequential else "=")
            continue
        cond = p.typed("bit")
        yes = block(p, sequential)
        no = block(p, sequential) if p.eat("else") else {}
        for name in types:
            if name not in yes and name not in no:
                continue
            if name in result:
                at.error("E_DUP", f"multiple writes to {name} on one path")
            if not sequential and (name not in yes or name not in no):
                at.error("E_LATCH", f"missing assignment to {name} on one branch")
            # A register missing on one branch retains the pre-edge value.
            old = Expr("ref", types[name], at, value=name)
            result[name] = mux(cond, yes.get(name, old), no.get(name, old), at)
    return result


def block(p, sequential):
    p.need("{")
    body = statements(p, sequential, "}")
    p.need("}")
    return body


def clocked(p):
    d = p.design
    d.variant = "clocked"
    if p.domain is not None:
        d.updates = statements(p, True, "comb")
    p.need("comb")
    d.drives = block(p, False)
