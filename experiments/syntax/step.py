"""Positional state and output tuples for the step proposal."""

from .parser import PRECEDENCE
from .values import fit, mux


def fields(p, types, read):
    """Use declaration order for both arity and contextual literal widths."""
    p.need("(")
    values = {}
    for i, (name, kind) in enumerate(types.items()):
        if (i and not p.eat(",")) or p.here.text == ")":
            p.here.error("E_ARITY", f"expected {len(types)} fields, missing {name}")
        values[name] = read(name, kind)
    if p.here.text == ",":
        p.here.error("E_ARITY", f"expected {len(types)} fields, found another")
    p.need(")")
    return values


def state(p):
    p.need("state")
    p.need("(")
    p.declare_reg()
    while p.eat(","):
        p.declare_reg()
    p.need(")")
    p.need("=")
    fields(p, p.reg_types, lambda name, kind: p.init_reg(name))


def starts_tuple(p):
    # Distinguish (condition) ? (...) : (...) from (value, ...) or (value).
    if p.here.text != "(":
        return False
    depth = 0
    for i in range(p.index, len(p.tokens)):
        text = p.tokens[i].text
        depth += (text == "(") - (text == ")")
        if not depth:
            following = p.tokens[i + 1].text
            return following != "?" and following not in PRECEDENCE
    p.here.error("E_SYNTAX", "unclosed tuple")


def step(p):
    d = p.design
    d.variant = "step"
    if p.domain is not None:
        p.need("step")
        p.need("=")
        def updates():
            return fields(p, p.reg_types, lambda name, kind: p.typed(kind))

        if starts_tuple(p):
            d.updates = updates()
        else:
            at = p.here
            cond = fit(p.expr(minimum=2), "bit", at)
            at = p.need("?")
            yes = updates()
            p.need(":")
            no = updates()
            d.updates = {n: mux(cond, yes[n], no[n], at) for n in p.reg_types}
    p.need("emit")
    d.drives = fields(p, p.out_types, lambda name, kind: p.typed(kind))
