"""Generate ordinary Xumi from static coordinates. No compiler or project dependency."""

from dataclasses import dataclass, field
from itertools import accumulate
import re

from .source import Source, origin


def repeat(count: int) -> range:
    """Check before constructing the loop, including the zero-trip case."""
    if type(count) is not int or count <= 0:
        raise ValueError(f"E_STATIC: expected a positive static integer, got {count!r}")
    return range(count)


def _check(axis, index, length):
    if type(index) is not int or not 0 <= index < length:
        raise ValueError(f"E_INDEX: {axis} expected static 0..{length-1}, got {index!r}")


@dataclass(frozen=True)
class Layout:
    """Pack a sequence of ragged rows. MSB order reverses elements, never their bits."""
    lengths: tuple[int, ...]
    width: int = 1
    first: str = "lsb"
    offset: int = 0
    _starts: tuple[int, ...] = field(init=False, repr=False)

    def __post_init__(self):
        if not isinstance(self.lengths, tuple) or not self.lengths:
            raise ValueError("E_SHAPE: expected a nonempty tuple of row lengths")
        for row, length in enumerate(self.lengths):
            if type(length) is not int or length <= 0:
                raise ValueError(f"E_SHAPE: row {row} expected positive static length, got {length!r}")
        repeat(self.width)
        if self.first not in ("lsb", "msb"):
            raise ValueError(f"E_ORDER: expected lsb or msb, got {self.first!r}")
        if type(self.offset) is not int or self.offset < 0:
            raise ValueError(f"E_OFFSET: expected nonnegative static offset, got {self.offset!r}")
        object.__setattr__(self, "_starts", tuple(accumulate(self.lengths, initial=0)))

    @property
    def bits(self) -> int:
        return self.width * self._starts[-1]

    def columns(self, row: int) -> range:
        _check("row", row, len(self.lengths))
        return range(self.lengths[row])

    def lsb(self, row: int, column: int) -> int:
        _check("row", row, len(self.lengths))
        _check(f"row {row} column", column, self.lengths[row])
        index = self._starts[row] + column
        if self.first == "msb":
            index = self._starts[-1] - index - 1
        return self.offset + self.width * index

    def at(self, signal: str, row: int, column: int) -> str:
        lo = self.lsb(row, column)
        if self.width == 1:
            return f"bit_at({signal}, {lo})"
        return f"slice({signal}, {lo + self.width - 1}, {lo})"


def _expressions(items):
    if isinstance(items, str):
        raise ValueError("E_SHAPE: expected a sequence of Xumi expressions")
    values = tuple(items)
    if not values or any(not isinstance(value, str) or not value.strip() for value in values):
        raise ValueError("E_SHAPE: expected one or more nonempty Xumi expressions")
    return values


def pack(low_first) -> str:
    """Balanced concatenation, with the first expression at the low end."""
    values = _expressions(low_first)

    def join(start, end):
        if end - start == 1:
            return values[start]
        split = (start + end) // 2
        return f"cat({join(split, end)}, {join(start, split)})"

    return join(0, len(values))


@dataclass(frozen=True)
class RuntimeIndex:
    """Unsigned signal, never a static subscript. Emit explicit Xumi comparisons and muxes."""
    signal: str
    bits: int

    def __post_init__(self):
        if not isinstance(self.signal, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", self.signal):
            raise ValueError(f"E_SIGNAL: expected a simple signal name, got {self.signal!r}")
        repeat(self.bits)

    def valid(self, count: int) -> str:
        repeat(count)
        if (count - 1).bit_length() > self.bits:
            raise ValueError(f"E_INDEX: {self.signal} has {self.bits} bits for {count} entries")
        if count.bit_length() > self.bits:
            return "1"
        return f"({self.signal} < {count})"

    def select(self, entries, *, default: str | None = None, indent: int | None = None) -> str:
        """Optional continuation indentation produces one comparison per line."""
        values = _expressions(entries)
        full = self.valid(len(values)) == "1"
        if default is None:
            if not full:
                raise ValueError(f"E_DEFAULT: {self.signal} needs fallback from code {len(values)}")
            values, default = values[:-1], values[-1]
        if not isinstance(default, str) or not default.strip():
            raise ValueError("E_DEFAULT: expected a nonempty Xumi expression")
        if indent is not None and (type(indent) is not int or indent < 0):
            raise ValueError("E_INDENT: expected a nonnegative indentation")
        separator = " " if indent is None else "\n" + " " * indent
        terms = []
        for i, value in enumerate(values):
            test = f"{self.signal} == {i}"
            if indent is not None:
                test = f"({test})"
            terms.append(f"{test} ? {value} :")
        return separator.join([*terms, default])


__all__ = ["Layout", "RuntimeIndex", "Source", "origin", "pack", "repeat"]
