"""A limited packed view and two explicit lowering strategies for reads."""
from dataclasses import dataclass


@dataclass(frozen=True)
class View:
    name: str
    shape: tuple[int, ...]
    width: int
    first: str

    def __post_init__(self):
        if not self.shape or any(type(n) is not int or n < 1 for n in (*self.shape, self.width)):
            raise ValueError(f"{self.name}: expected positive constant dimensions and width")
        if self.first not in ("lsb", "msb"):
            raise ValueError(f"{self.name}: expected lsb or msb, got {self.first}")

    def at(self, *coords: int) -> str:
        """Outer dimension first. Reverse element order, never the bits inside an element."""
        if len(coords) != len(self.shape):
            raise ValueError(f"{self.name}: expected rank {len(self.shape)}, got {coords}")
        offset = 0
        size = 1
        for axis, (n, i) in enumerate(zip(self.shape, coords, strict=True)):
            if type(i) is not int or not 0 <= i < n:
                raise ValueError(f"{self.name} axis {axis}: expected static 0..{n-1}, got {i!r}")
            offset = offset * n + i
            size *= n
        lo = (offset if self.first == "lsb" else size - 1 - offset) * self.width
        if self.width == 1:
            return f"bit_at({self.name}, {lo})"
        return f"slice({self.name}, {lo+self.width-1}, {lo})"


def pack(low_first):
    if not low_first:
        raise ValueError("cannot pack an empty vector")
    if len(low_first) == 1:
        return low_first[0]
    split = len(low_first) // 2
    return f"cat({pack(low_first[split:])}, {pack(low_first[:split])})"


@dataclass(frozen=True)
class Index:
    signal: str
    bits: int

    def __post_init__(self):
        if type(self.bits) is not int or not 1 <= self.bits <= 16:
            raise ValueError(f"{self.signal}: this experiment needs 1..16 address bits")

    def chain(self, entries, *, default=None):
        """Ordered by address. Return individual terms for the consuming template."""
        count = len(entries)
        if not 0 < count <= 1 << self.bits:
            raise ValueError(f"{self.signal}: {count} entries do not fit {self.bits} bits")
        if default is None and count != 1 << self.bits:
            raise ValueError(f"{self.signal}: specify fallback for addresses {count}..{(1<<self.bits)-1}")
        terms = [f"{self.signal} == {i} ? {value} :" for i, value in enumerate(entries)]
        if default is None:
            terms.pop()
            default = entries[-1]
        return terms + [default]

    def tree(self, prefix, entries):
        """Dense binary mux. Do not choose padding or a memory port on behalf of the caller."""
        if len(entries) != 1 << self.bits:
            raise ValueError(f"{self.signal}: expected {1<<self.bits} leaves, got {len(entries)}")
        lines = []
        layer = entries
        for bit in range(self.bits):
            next_layer = []
            for i in range(0, len(layer), 2):
                key = f"{prefix}_{i << bit}_{((i+2) << bit)-1}"
                lines.append(f"let {key} = bit_at({self.signal}, {bit}) ? {layer[i+1]} : {layer[i]}")
                next_layer.append(key)
            layer = next_layer
        return lines
