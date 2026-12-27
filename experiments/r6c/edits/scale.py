"""Independent capacity probe for the shared RAM's two-client arbitration rule."""
from pathlib import Path
from types import SimpleNamespace

from ...irq_scale.generate import packed
from ...stage6a.oracle import vectors_text

LANES = 24
SIZES = (100, 1000, 9999, 10000, 10001)
TOP = "DmaMatrix"


def widths(children):
    # One bank and 24 active selectors per group; only the final group varies.
    banks = (children + 1) // (LANES + 1)
    last = children - (banks - 1) * (LANES + 1) - 1
    if banks < 2 or not LANES-1 <= last <= LANES+1:
        raise ValueError("expected a multiple of 25 plus or minus one")
    return (LANES,) * (banks-1) + (last,)


def bank(symbol, width):
    lines = [f"module {symbol}(", "    in clk: clock, in rst: bit,",
             f"    in cpu: uint[{width}], in dma: uint[{width}], in ready: uint[{width}],",
             f"    out grant: uint[{width}], out dma_fire: uint[{width}]",
             ") {", "    sync rising(clk) reset high(rst) {"]
    for n in range(width):
        lines.extend([f"        inst t{n} = Turn(clk = clk, rst = rst, cpu = bit_at(cpu, {n}),",
                      f"            dma = bit_at(dma, {n}), ready = bit_at(ready, {n}))"])
    for pin in ("grant", "dma_fire"):
        bus = packed([f"t{i}.{pin}" for i in range(width)])
        lines.append(f"        drive {pin} = {bus}")
    return "\n".join([*lines, "    }", "}", ""])


def generate(children, *, exchange=False):
    layout = widths(children)
    files = {"Turn.xdl": Path(__file__).with_name("Turn.xdl").read_text()}
    graph = {TOP: {}, "Turn": {}}
    pins = ["    in clk: clock", "    in rst: bit"]
    lines = ["    sync rising(clk) reset high(rst) {"]
    outputs = []
    for i, width in enumerate(layout):
        kind = "GrantBank" if width == LANES else "GrantTail"
        if kind not in graph:
            graph[kind] = {f"t{j}": "Turn" for j in range(width)}
            files[kind+".xdl"] = bank(kind, width)
        graph[TOP][f"g{i}"] = kind
        pins.extend(f"    in {p}{i}: uint[{width}]" for p in ("c", "d", "r"))
        pins.extend(f"    out {p}{i}: uint[{width}]" for p in ("grant", "dma"))
        peer = 1-i if exchange and i in (0, 1) else i
        lines.extend([f"        inst g{i} = {kind}(clk = clk, rst = rst,",
                      f"            cpu = c{peer}, dma = d{peer}, ready = r{peer})"])
        outputs.extend([f"        drive grant{i} = g{i}.grant", f"        drive dma{i} = g{i}.dma_fire"])
    files[TOP+".xdl"] = "\n".join([f"module {TOP}(", ",\n".join(pins), ") {", *lines, *outputs, "    }", "}", ""])
    return files, graph


def workload(children):
    """Encode a unique 1-based index in each path's single-client choices.

    Only contention reads the preceding winner. Block both clients for one
    cycle, then require two grants with alternating priorities.
    """
    layout = widths(children)
    total = sum(layout)
    rows = []

    def sample(reset, cpu, dma, ready, before, after):
        pins, pre, post = dict(rst=reset), {}, {}
        base = 0
        for i, width in enumerate(layout):
            mask = (1 << width)-1
            pins[f"c{i}"] = (cpu >> base) & mask
            pins[f"d{i}"] = (dma >> base) & mask
            pins[f"r{i}"] = mask if ready else 0
            pre[f"grant{i}"] = post[f"grant{i}"] = mask if ready else 0
            pre[f"dma{i}"] = (before >> base) & mask
            post[f"dma{i}"] = (after >> base) & mask
            base += width
        rows.append((pins, post, pre if rows else None))

    sample(1, 0, 0, False, 0, 0)
    full = (1 << total)-1
    for bit in range(total.bit_length()):
        odd = sum(1 << i for i in range(total) if ((i+1) >> bit) & 1)
        even = full ^ odd
        sample(0, even, odd, True, odd, odd)
        sample(0, full, full, False, 0, 0)
        sample(0, full, full, True, even, odd)
        sample(0, full, full, True, odd, even)
    return rows, vectors_text(SimpleNamespace(vectors=rows))
