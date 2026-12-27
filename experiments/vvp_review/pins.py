"""Decode only the checked N4 testbench layout, in packed declaration order."""
from dataclasses import dataclass
import re

from ..n4a.hardware.bench import bench


@dataclass(frozen=True)
class Layout:
    top: str
    inputs: dict
    outputs: dict
    count: int

    @property
    def bits(self):
        return sum(self.outputs.values())

    def read(self, text):
        lines = text.splitlines()
        width = sum(self.inputs.values()) + 2 * self.bits
        digits = (width+3)//4
        if len(lines) != self.count or any(len(line) != digits or
                not re.fullmatch("[0-9a-f]+", line) or int(line, 16) >= 1 << width for line in lines):
            raise ValueError("expected a full N4 two-state trace")
        return lines


def layout(text):
    # The sorted archive's signal map cannot supply packing order. Rebuild
    # the complete trusted template to validate declarations and timing.
    first = text.partition(" dut(")[0]
    top = first.splitlines()[-1].strip() if first.strip() else ""
    count = re.search(r"samples \[0:([0-9]+)\];", text)
    if not count or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$]*", top):
        raise ValueError("expected an N4 testbench")
    declarations = re.findall(r"(reg|wire) \[(\d+):0\] (\w+);", first)
    inputs, outputs = [{name: int(msb)+1 for kind, msb, name in declarations if kind == role}
                       for role in ("reg", "wire")]
    n = int(count[1]) + 1
    if not inputs or not outputs or text != bench(inputs, outputs, n, top=top):
        raise ValueError("unsupported N4 port order or sampling contract")
    return Layout(top, inputs, outputs, n)


def challenge(model, lines, phase):
    # Flip only an expected output. With the original DUT the complete
    # observed word must still equal the untouched archived expectation.
    fields = list(model.outputs.items())
    wide = [(n, w) for n, w in fields if w >= 8] or fields
    if phase == "before" and model.count > 1:
        index, (name, width), offset = 1, wide[0], model.bits
    elif phase == "after":
        index, (name, width), offset = model.count-1, wide[-1], 0
    else:
        raise ValueError("first pre-reset observation is undefined")
    bit = width//2
    shift = bit
    for signal, length in reversed(fields):
        if signal == name:
            break
        shift += length
    old = int(lines[index], 16)
    original = (old >> offset) & ((1 << model.bits)-1)
    wrong = original ^ (1 << shift)
    rows = lines.copy()
    rows[index] = f"{old ^ (1 << (shift+offset)):0{len(lines[index])}x}"
    expected = f"FAIL {index+1} {phase} {wrong:0{model.bits}b} {original:0{model.bits}b}"
    return "\n".join(rows)+"\n", expected, name, bit


def response(model, text):
    lines = text.strip().splitlines()
    def trailer(rest):
        return all(re.fullmatch(
            r"- tb\.v:\d+: Verilog \$finish|- S i m u l a t i o n .*|- Verilator: .*",
            line) for line in rest)

    if not lines:
        raise ValueError("missing simulation result")
    if lines[0] == f"PASS {model.count}" and trailer(lines[1:]):
        return {"status": "ok", "samples": model.count}
    match = re.fullmatch(r"FAIL (\d+) (before|after) ([01]+) ([01]+)", lines[0])
    if not match:
        raise ValueError(f"bad completion marker: {lines[0][:100]}")
    sample, phase, want, got = match.groups()
    if (not (1 <= int(sample) <= model.count) or (int(sample) == 1 and phase == "before")
            or len(want) != model.bits or len(got) != model.bits or want == got):
        raise ValueError("invalid first mismatch")
    # Verilator 5.048 can exit the loop on $finish and also print the
    # partial counter. Preserve this symptom only as part of a *failure*.
    extra = {}
    line = 16 if phase == "before" else 21
    if lines[1:4] == [f"- tb.v:{line}: Verilog $finish", f"PASS {int(sample)-1}",
                      "- tb.v:26: Verilog $finish"] and trailer(lines[4:]):
        extra["partial_marker_after_failure"] = lines[2]
    elif not trailer(lines[1:]):
        raise ValueError("ambiguous simulation failure")
    start = 0
    for name, width in model.outputs.items():
        for index in range(start, start+width):
            if want[index] != got[index]:
                return dict(status="mismatch", sample=int(sample), phase=phase, port=name,
                            bit=start+width-1-index, expected=int(want[index]), actual=int(got[index]), **extra)
        start += width
    raise ValueError("unmapped mismatch")
