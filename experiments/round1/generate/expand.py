"""Static parameters and source-bearing expansions. No access to HDL signals."""
from dataclasses import dataclass, field
import inspect
from pathlib import Path


def bounded(name, value, lo, hi):
    if type(value) is not int or not lo <= value <= hi:
        raise ValueError(f"E_STATIC {name}: expected integer {lo}..{hi}, got {value!r}")
    return value


@dataclass
class Block:
    lines: list[str] = field(default_factory=list)
    origins: list[tuple[str, int]] = field(default_factory=list)

    _keys: set[str] = field(default_factory=set, init=False)

    def emit(self, key, *lines):
        if key in self._keys:
            raise ValueError(f"E_DUPLICATE expansion key {key}")
        self._keys.add(key)
        caller = inspect.currentframe().f_back
        origin = key, caller.f_lineno
        del caller
        self.lines.extend(lines)
        self.origins.extend([origin] * len(lines))

    def text(self):
        return "\n".join(self.lines) + "\n"

    def check(self, name, first, original):
        """Check a fixed source range, including whitespace and its last newline."""
        expected = original.splitlines(keepends=True)
        actual = self.text().splitlines(keepends=True)
        for i in range(max(len(actual), len(expected))):
            want = expected[i] if i < len(expected) else ""
            got = actual[i] if i < len(actual) else ""
            if got != want:
                key, template = self.origins[i] if i < len(actual) else ("<end>", 0)
                col = next((j for j, pair in enumerate(zip(want, got)) if pair[0] != pair[1]),
                           min(len(want), len(got))) + 1
                raise ValueError(f"E_LAYOUT {name}:{first+i}:{col} {key} "
                                 f"({Path(__file__).name}:{template}): expected {want!r}, got {got!r}")


def mesh(rows, cols):
    # Single decimal digit per coordinate, matching the original instance names.
    rows = bounded("rows", rows, 1, 10)
    cols = bounded("cols", cols, 1, 10)
    out = Block()
    for c in range(cols):
        out.emit(f"load{c}", f"        let load{c} = load_weight & bit_at(load_col_oh, {c})")
    out.emit("boundary", "", "        // The north boundary provides zeros. Row skew is applied outside the array.")
    for r in range(rows):
        if r:
            out.emit(f"gap{r}", "")
        out.emit(f"row{r}", f"        let row_weight{r} = slice(weight_col, {8*r+7}, {8*r})",
                 f"        let west{r} = slice(act_west, {8*r+7}, {8*r})")
        for c in range(cols):
            west = f"pe{r}{c-1}.act_out" if c else f"west{r}"
            north = f"pe{r-1}{c}.psum_out" if r else "0"
            out.emit(f"pe{r}{c}", f"        inst pe{r}{c} = Pe(clk = clk, rst_n = rst_n, load_weight = load{c},",
                     f"                       weight_in = row_weight{r}, act_in = {west}, psum_in = {north})")
    return out


def reduce_pairs(terms):
    # Carry the final term across a level unchanged, with no phantom operand.
    bounded("reduction", len(terms), 1, 32)
    if len(terms) == 1:
        return terms[0]
    while len(terms) > 1:
        terms = [f"({a} +% {b})" for a, b in zip(terms[::2], terms[1::2])] + (
            terms[-1:] if len(terms) % 2 else [])
    return terms[0][1:-1]


def taps(coefficients):
    # Keep the existing 19-bit accumulator and 8-bit samples.
    n = bounded("taps", len(coefficients), 1, 8)
    out = Block()
    for i, coefficient in enumerate(coefficients):
        b = bounded(f"b[{i}]", coefficient, -128, 127) % 256
        a = f"d{i}" if i else "data_in"
        out.emit(f"m{i}", f"        inst m{i} = Mul8(a = {a}, b = {b})")
    out.emit("sign", "", "        // Each product needs three additional sign bits before summation.")
    for i in range(n):
        out.emit(f"s{i}", f"        let s{i} = bit_at(m{i}.product, 15)")
    for i in range(n):
        out.emit(f"p{i}", f"        let p{i} = cat(cat(s{i}, cat(s{i}, s{i})), m{i}.product)")
    total = reduce_pairs([f"p{i}" for i in range(n)])
    out.emit("total", f"        let total = {total}")
    return out


def groups(count):
    count = bounded("groups", count, 1, 32)
    out = Block()
    for i in range(count):
        out.emit(f"group{i}", f"        inst group{i} = IrqBank(clk = clk, rst = rst, events = events{i},",
                 f"                               configure = configure & (bank == {i}), mask = mask,",
                 f"                               take = grant & (chosen == {i}))")
    return out


def cells():
    out = Block()
    for i in range(32):
        out.emit(f"line{i}", f"        inst line{i} = IrqCell(clk = clk, rst = rst, pulse = bit_at(events, {i}),",
                 f"                              take = take & (selected == {i}))")
    return out
