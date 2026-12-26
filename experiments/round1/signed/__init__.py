"""F07 experiment. Emit ordinary XDL from explicit, equal-width signed views."""
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def dimension(value, lo, hi, label):
    if type(value) is not int or not lo <= value <= hi:
        raise ValueError(f"{label}: expected integer {lo}..{hi}, got {value!r}")


@dataclass(frozen=True)
class Signed:
    """A view on an existing unsigned bit pattern, with no implicit extension."""
    name: str
    width: int

    def __post_init__(self):
        dimension(self.width, 2, 64, self.name)

    def less(self, other):
        if not isinstance(other, Signed) or other.width != self.width:
            raise ValueError(f"{self.name}: expected signed[{self.width}], got {other!r}")
        bias = 1 << (self.width - 1)
        return f"({self.name} ^ {bias}) < ({other.name} ^ {bias})"

    def extend(self, target, output, temp="sign_fill"):
        """Emit (helper bindings, result binding). No narrowing or wrapping."""
        x, w = self.name, self.width
        dimension(target, w + 1, min(64, 2*w), x)
        sign = f"bit_at({x}, {w-1})"
        extra = target - w
        if extra == 1:
            return [], f"let {output} = cat({sign}, {x})"
        if extra == w:
            sign += f" ? ({x} | {(1 << w) - 1}) : ({x} & 0)"
            fill = temp
        else:
            fill = temp
            for _ in range(extra - 1):
                fill = f"cat({temp}, {fill})"
        return [f"let {temp} = {sign}"], f"let {output} = cat({fill}, {x})"

    def right(self, amount, bits, *, gate=None, sign="sign", fill="fill",
              stage="s", port=None):
        """Shift by the selected low bits. Require every amount to be in range."""
        dimension(bits, 1, self.width.bit_length() - 1, amount)
        previous, top = self.name, self.width - 1
        select = f"{gate} & " if gate else ""
        helpers = [f"let {sign} = {select}bit_at({previous}, {top})"]
        steps = []
        pad = sign
        for i in range(bits):
            size = 1 << i
            if i:
                new = f"{fill}{size}"
                helpers.append(f"let {new} = cat({pad}, {pad})")
                pad = new
            expr = f"cat({pad}, slice({previous}, {top}, {size}))"
            result = f"{stage}{size}"
            binding = f"drive {port}" if port and i == bits-1 else f"let {result}"
            steps.append(f"{binding} = bit_at({amount}, {i}) ? {expr} : {previous}")
            previous = result
        return helpers, steps


def fragments():
    """1-based locations and independently rendered statements, without indentation."""
    a = Signed("a", 32)
    alu = "rv32/Alu32"
    yield alu, 4, ["let signed_lt = " + a.less(Signed("b", 32))]
    pad, steps = a.right("b", 5, gate="arith", sign="sign1", fill="sign", stage="r")
    yield alu, 6, pad
    yield alu, 20, steps
    pad, steps = Signed("value", 22).right("amount", 4, port="shifted")
    yield "dsp/CordicShift", 3, pad + steps

    for path, start, source, width, dest in (
            ("mac/Mul8", 3, "a", 8, "x0"),
            ("tiny_tpu/Pe", 17, "mul.product", 16, "extended")):
        helpers, binding = Signed(source, width).extend(width*2, dest)
        yield path, start, helpers + [binding]
    taps = [Signed(f"m{i}.product", 16).extend(19, f"p{i}", f"s{i}") for i in range(5)]
    yield "dsp/Fir5", 22, [h for helpers, _ in taps for h in helpers] + [v for _, v in taps]
    for n, (source, dest) in enumerate((("mul.product", "product_ext"), ("addend", "addend_ext"))):
        helpers, binding = Signed(source, 16).extend(17, dest)
        yield "dsp/FixedPipe", 24+n, helpers + [binding]


def check(fragments):
    """Check exact bytes in the corresponding statement spans, including LF."""
    counts = {}
    for path, start, statements in fragments:
        lines = (ROOT / "examples" / (path + ".xdl")).read_bytes().splitlines(keepends=True)
        indent = b"    " if path in ("rv32/Alu32", "dsp/CordicShift", "mac/Mul8") else b"        "
        for n, statement in enumerate(statements, start):
            expected = indent + statement.encode() + b"\n"
            if lines[n-1] != expected:
                raise ValueError(f"{path}.xdl:{n}:1: expected {expected!r}, got {lines[n-1]!r}")
            counts[path] = counts.get(path, 0) + 1
    return counts
