"""Backend-independent values shared by all three XDL syntaxes."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

# A positive integer denotes uint[W]. bit is distinct even when W == 1.
Kind = int | Literal["bit", "clock", "reset"]


def width(kind: Kind) -> int:
    return kind if isinstance(kind, int) else 1


def label(kind: Kind) -> str:
    return f"uint[{kind}]" if isinstance(kind, int) else kind


@dataclass(frozen=True, slots=True)
class Token:
    text: str
    line: int
    column: int

    def error(self, code, message):
        raise ValueError(f"{self.line}:{self.column}: {code}: {message} (at {self.text!r})")


@dataclass(frozen=True, slots=True, eq=False)
class Expr:
    """One hardware operation. Identity preserves sharing and distinct use sites.

    References use raw XDL names. Constants store an unsigned integer. A slice
    stores its low index; its result width determines the high index.
    """

    op: str
    kind: Kind
    at: Token
    args: tuple[Expr, ...] = ()
    value: int | str | None = None

    @property
    def width(self) -> int:
        return width(self.kind)


def nodes(roots):
    """Visit operands before users, once per distinct node across all roots."""
    seen = set()
    for root in roots:
        pending = [(root, False)]
        while pending:
            node, ready = pending.pop()
            if node in seen:
                continue
            if node.args and not ready:
                pending.append((node, True))
                pending.extend((arg, False) for arg in reversed(node.args))
            else:
                seen.add(node)
                yield node
