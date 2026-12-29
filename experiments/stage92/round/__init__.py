"""Stage 92 signed nearest-even conversion and its two different applications."""

from collections import deque
from pathlib import Path

from experiments.stage5.runner import edit

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
CANDIDATE = HERE.parent / "candidate"
FORMATS = {"v": "read_verilog", "sv": "read_verilog -sv",
           "rtlil": "read_rtlil", "gates": "read_rtlil"}


def nearest(value, fractional):
    """Round the magnitude, restore the sign. Independent of the DUT's signed floor."""
    scale = 1 << fractional
    magnitude, remainder = divmod(abs(value), scale)
    if remainder * 2 > scale or (remainder * 2 == scale and magnitude % 2):
        magnitude += 1
    return (-magnitude if value < 0 else magnitude), int(remainder != 0)


def convert(word, w, f):
    signed = word - (1 << w) if word >= 1 << (w - 1) else word
    result, lost = nearest(signed, f)
    return dict(rounded=result % (1 << (w - f + 1)), inexact=lost)


def quant(arm):
    """Change precision, then rounding alone. Bias, scaling and publication stay put."""
    source = (ROOT / "examples/conv/Quant.xdl").read_text()
    if arm == "original":
        return source
    prefix = "import std.numeric as Q\n" + source[:source.index("    // floor(")]
    rounding = source[source.index("    // floor("):source.index("    // 2^26")]
    if arm == "manual":
        rounding = edit(rounding, "let base = slice(scaled, 33, 8)",
                        "let base = cat(bit_at(scaled, 33), slice(scaled, 33, 8))")
    elif arm == "library":
        rounding = """    inst quant = Q.XRoundEven[W = 34, F = 8](data_in = scaled)
    let rounded = quant.rounded
"""
    elif arm != "narrow":
        raise ValueError(arm)
    width = 26 if arm == "narrow" else 27
    return prefix + rounding + f"""    inst limit = Q.XNarrow[W = {width}, N = 8](data_in = rounded)
    drive q = limit.saturated
}}
"""


def transmitter(arm):
    """Project adaptation: capture the measured divisor only when starting a frame."""
    src = (ROOT / "examples/uart/UartTx.xdl").read_text()
    src = edit(src, "UartTx[DIV: pos = 3]", "MeterTx")
    src = edit(src, "out ready_in: bit, out tx: bit",
               "in elapsed: uint[9], out ready_in: bit, out tx: bit,\n"
               "    out interval: uint[7], out inexact: bit")
    src = edit(src, "reg phase: uint[bits(DIV - 1)] = 0", """reg phase: uint[7] = 0
        reg period_count: uint[7] = 1
        reg fractional: bit = 0""")
    if arm == "manual":
        estimate = """let base = cat(z, slice(span, 8, 3))
        let rem = slice(span, 2, 0)
        let half_up = (rem > 4) | ((rem == 4) & bit_at(base, 0))
        let divisor = half_up ? base +% 1 : base
        let lost = rem != 0"""
    elif arm == "library":
        src = "import std.numeric as Q\n" + src
        estimate = """inst estimate = Q.XRoundEven[W = 10, F = 3](data_in = cat(z, span))
        let divisor = slice(estimate.rounded, 6, 0)
        let lost = estimate.inexact"""
    else:
        raise ValueError(arm)
    src = edit(src, "let tick = phase == DIV - 1", f"""let z: bit = 0
        let span = elapsed < 8 ? 8 : elapsed
        {estimate}
        let tick = phase == (period_count -% 1)""")
    src = edit(src, "next phase =", """next period_count = launch ? divisor : period_count
        next fractional = launch ? lost : fractional
        next phase =""")
    return edit(src, "drive tx = line", """drive tx = line
        drive interval = period_count
        drive inexact = fractional""")


def uart_rows():
    """A FIFO and a list of line levels, not a phase-counter implementation."""
    queue, wire = deque(), deque()
    spans = (20, 28, 12, 17, 24, 0, 7, 8, 11, 511, 504, 508, 4, 29, 40, 37)
    interval, inexact, start, payload = 1, 0, 0, 0x5A

    def pins():
        return dict(ready_in=int(len(queue) < 2 or len(wire) <= 1), tx=wire[0] if wire else 1,
                    interval=interval, inexact=inexact)

    held = False
    for i in range(3100):
        reset = int(i in (0, 197, 2588))
        valid = int(held or i < 2510 or 2589 <= i < 2593)
        launch = len(wire) <= 1 and bool(queue)
        span = spans[start % len(spans)] if launch else (i * 103) % 512
        inputs = dict(rst=reset, valid_in=valid, data_in=payload, elapsed=span)
        before = pins()
        held = valid and not reset and not before['ready_in']
        if reset:
            queue.clear()
            wire.clear()
            interval, inexact = 1, 0
        else:
            if wire:
                wire.popleft()
            if launch:
                start += 1
                frame = queue.popleft()
                interval, inexact = nearest(max(span, 8), 3)
                for bit in [0, *(frame >> n & 1 for n in range(8)), 1]:
                    wire.extend([bit] * interval)
            if valid and before["ready_in"]:
                queue.append(payload)
                payload = (payload + 179) % 256
        yield inputs, pins(), before if i else None
