"""Check parameter predicates during elaboration, before reading the body."""

from dataclasses import dataclass
import operator

from .ir import Token
from .values import natural


COMPARISONS = {
    "==": operator.eq, "!=": operator.ne, "<": operator.lt,
    "<=": operator.le, ">": operator.gt, ">=": operator.ge,
}


@dataclass(frozen=True, slots=True)
class Constraint:
    text: str
    at: Token


def parse_constraints(p) -> tuple[Constraint, ...]:
    constraints = []
    while p.here.text == "where":
        at = p.need("where")
        start = end = p.index
        while p.tokens[end].text not in ("where", "{", "<end>"):
            end += 1
        text = " ".join(token.text for token in p.tokens[start:end])
        try:
            # Stop before comparison precedence. Both operands must elaborate
            # to naturals, including any nested expressions or builtin calls.
            left = natural(p.expr(minimum=6), at)
            op = p.here
            if op.text not in COMPARISONS:
                raise ValueError("expected ==, !=, <, <=, > or >=")
            p.index += 1
            right = natural(p.expr(minimum=6), op)
            if p.index != end:
                raise ValueError("use one comparison per where clause")
        except ValueError as exc:
            at.error("E_CONSTRAINT", f"invalid constraint {text!r}: {exc}")
        if not COMPARISONS[op.text](left, right):
            at.error("E_CONSTRAINT", f"{text} failed ({left} {op.text} {right})")
        constraints.append(Constraint(text, at))
    return tuple(constraints)
