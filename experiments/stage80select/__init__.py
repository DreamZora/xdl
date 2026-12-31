"""Independent per-bit expectations for packed selection and address decoding."""
from dataclasses import dataclass
from itertools import product
from pathlib import Path

from ..evidence import read_json
from ..stage78lang import require, word

from experiments.holdout import original

HERE = original(Path(__file__).resolve().parents[0])
RC2_BUILD = "cf3c7c2da9278502ad82f626c0b89a875c6338e2d95531cfa50233cf3aecf7b2"


def rc2_build():
    return read_json(RC2_BUILD, "experiments/stage83build/rc2/results.json")["builds"][0]


def ternary(width):
    for row in product("01x", repeat=width):
        yield "".join(row)


def addresses(n):
    return max(1, (n - 1).bit_length())


def completions(pattern):
    """Only resolve index bits. A selected unknown data bit stays unknown."""
    for values in product(*[("0", "1") if c == "x" else (c,) for c in pattern]):
        yield int("".join(values), 2)


@dataclass(frozen=True)
class Case:
    n: int
    w: int = 0  # Absent on a decoder.

    @property
    def name(self):
        return "Select" if self.w else "Decode"

    @property
    def key(self):
        return self.name + "-" + str(self.n) + (f"x{self.w}" if self.w else "")

    @property
    def inputs(self):
        ports = dict(words=self.n*self.w) if self.w else {}
        return dict(ports, index=addresses(self.n))

    @property
    def outputs(self):
        return dict(data_out=self.w, valid=1) if self.w else dict(one_hot=self.n, valid=1)

    @property
    def params(self):
        return dict(N=self.n, W=self.w) if self.w else dict(N=self.n)

    def inputs_text(self):
        if not self.w or self.n == 1 or (self.n, self.w) == (3, 2):
            yield from ternary(sum(self.inputs.values()))
            return
        k = self.n*self.w
        tagged = "".join(word((1 << (self.w-1)) | i, self.w) for i in reversed(range(self.n)))
        for data in ("0"*k, "1"*k, tagged):
            for index in ternary(addresses(self.n)):
                if self.w <= 64 or "x" not in index:
                    yield data + index

    def expect(self, bits):
        """Oracle by enumerating compatible addresses, independent of the barrel shifter."""
        width = addresses(self.n)
        words = bits[:-width]
        require(len(words) == self.n*self.w and set(bits) <= set("01x"), bits)
        choices = []
        for index in completions(bits[-width:]):
            if index >= self.n:
                choices.append("0"*((self.w or self.n)+1))
            elif self.w:
                start = len(words) - (1+index)*self.w
                choices.append(words[start:start+self.w]+"1")
            else:
                choices.append(word(1 << index, self.n)+"1")
        return "".join(col[0] if len(set(col)) == 1 else "x"
                       for col in zip(*choices, strict=True))


CASES = (Case(1, 1), Case(3, 2), Case(2, 16), Case(4, 8), Case(4, 24), Case(16, 8),
         Case(16, 65), Case(1), Case(3), Case(4), Case(64))


def unpack(widths, bits):
    result = {}
    for name, width in widths.items():
        result[name] = int(bits[:width], 2)
        bits = bits[width:]
    require(not bits, "unconsumed bits")
    return result


def compare(case, rows, trace):
    """Count conservative X per pin, fail immediately on a false definite value."""
    lost = {}
    for (bits, expected), got in zip(rows, trace, strict=True):
        require(set(got) == set(case.outputs), got)
        start = 0
        for name, width in case.outputs.items():
            actual = got[name]
            want = expected[start:start+width]
            start += width
            if actual == want:
                continue
            require("x" in bits and all(a == b or b == "x" for a, b in zip(want, actual, strict=True)),
                    (case.key, bits, name, want, actual))
            info = lost.setdefault(name, dict(rows=0, bits=0, first=[bits, want, actual]))
            info["rows"] += 1
            info["bits"] += sum(a != b for a, b in zip(want, actual, strict=True))
    return lost
