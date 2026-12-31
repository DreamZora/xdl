"""First-round experiment. Lower ranked partial writes to one explicit Xumi next."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Write:
    rank: int
    guard: str | None
    mask: int | str
    value: str


def merge(width, old, guard, mask, value):
    """Library form. Operands are already aligned Xumi expressions over old state."""
    if type(width) is not int or width < 1:
        raise ValueError(f"expected positive width, got {width!r}")
    full = (1 << width) - 1
    if type(mask) is int:
        if not 0 < mask <= full:
            raise ValueError(f"mask {mask} outside 1..{full}")
    elif not isinstance(mask, str) or not mask.strip():
        raise ValueError(f"expected integer mask or Xumi expression, got {mask!r}")
    if mask == full:
        new = value
    else:
        keep = full ^ mask if type(mask) is int else f"(({mask}) ^ {full})"
        new = f"(({old} & {keep}) | (({value}) & ({mask})))"
    return new if guard is None else f"({guard}) ? {new} : {old}"


def lower(name, width, *writes):
    """Higher rank wins. Reject ties even for apparently disjoint fields."""
    if not writes:
        raise ValueError(f"{name}: empty write set")
    ranks = set()
    for index, w in enumerate(writes, 1):
        if type(w.rank) is not int or w.rank in ranks:
            raise ValueError(f"{name} item {index}: expected unique integer rank, got {w.rank!r}")
        ranks.add(w.rank)
    current = name
    lines = []
    for i, w in enumerate(sorted(writes, key=lambda w: w.rank), 1):
        try:
            expression = merge(width, current, w.guard, w.mask, w.value)
        except ValueError as exc:
            raise ValueError(f"{name} rank {w.rank}: {exc}") from exc
        if i < len(writes):
            current = f"{name}_step{i}"
            lines.append(f"let {current} = {expression}")
        else:
            lines.append(f"next {name} = {expression}")
    return "\n        ".join(lines)
