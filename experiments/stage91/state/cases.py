"""Inputs and independent expected bit patterns. No compiler output is used as an oracle."""

from dataclasses import dataclass
import json
from pathlib import Path
import re

from ...evidence import read_bytes

# 91 compared three builds on one immutable fixture set. The 97/98 callers
# reuse the generators on their own live inputs, not the historical result.
REVISION = "990f9b37998b15b7ebf6be934cdf5a2df3442b72081b4251e37b51ff3d3dc9b0"
ROOT = Path(__file__).resolve().parents[3]
EXAMPLES = ROOT / "examples"


def text(path, revision):
    if revision is None:
        return (ROOT / path).read_text()
    return read_bytes(revision, path).decode()


def source(name, revision=None):
    suffix = ".xdl" if revision else ".xum"
    return text(f"examples/{name}{suffix}", revision)


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise ValueError(old)
    return text.replace(old, new)


@dataclass
class Case:
    name: str
    xumi: str
    # Ports are ordered. Multi-bit inputs give their width, e.g. addr:2.
    inputs: str
    outputs: str
    # A row is (input values, expected output bit strings), in port order.
    events: list
    # None means the implicit single-edge API must reject this design.
    samples: list | None = None
    args: tuple = ()

    @property
    def ports(self):
        return {p.split(":")[0]: int(p.split(":")[-1]) if ":" in p else 1
                for p in self.inputs.split()}


def clocks(revision=None):
    for edge in ("rising", "falling", "both"):
        inactive = int(edge == "falling")
        active = 1 - inactive
        samples = [((0, 1, 1), "0"), ((1, 1, 1), "1"), ((1, 0, 0), "1"), ((1, 1, 0), "0")]
        # Unlike two separate single-edge registers, both edges update the same state.
        events = [((inactive, 1, 0, 0), "x"), ((active, 0, 1, 1), "0"),
                  ((inactive, 1, 1, 1), "1" if edge == "both" else "0"),
                  ((active, 1, 1, 1), "1"), ((inactive, 1, 0, 0), "1"),
                  ((active, 1, 0, 0), "1"), ((inactive, 1, 1, 0), "0" if edge == "both" else "1"),
                  ((active, 1, 1, 0), "0")]
        yield Case(edge, source("clocks/" + edge, revision), "clk rst_n enable d", "q", events,
                   None if edge == "both" else samples)
    for gate in ("high", "low"):
        on = int(gate == "high")
        off = 1 - on
        yield Case(gate, source("clocks/" + gate, revision), "gate d", "q",
                   [((off, 0), "x"), ((on, 0), "0"), ((on, 1), "1"),
                    ((off, 1), "1"), ((off, 0), "1"), ((on, 0), "0")])
    # The initial event sets clock history without sampling either phase.
    yield Case("phases", source("clocks/phases", revision), "clk a b", "a_q b_q",
               [((0, 0, 1), "x x"), ((1, 1, 1), "1 x"), ((0, 0, 0), "1 0"),
                ((1, 0, 1), "0 0"), ((0, 0, 1), "0 1")])
    suffix = ".xdl" if revision else ".xum"
    fixture = text(f"experiments/stage6b/fixtures/async_high{suffix}", revision)
    for mode, expected in (("async", "110000011"), ("async_sync", "111111011")):
        seq = [(0, 1), (0, 0), (1, 0), (0, 0), (1, 0), (0, 0), (1, 0), (1, 1), (0, 1)]
        events = [((clk, rst, 0), q) for (clk, rst), q in zip(seq, expected, strict=True)]
        yield Case(mode, replace_once(fixture, "async", mode), "clk rst d", "q", events)


def channels(revision=None):
    inputs = "clk_src clk_dst rst_src rst_dst_n data_in"
    outputs = "held_out seen_out"
    events = []
    for line in text("examples/clocks/level.jsonl", revision).splitlines():
        row = json.loads(line)
        events.append((tuple(row["inputs"][key] for key in inputs.split()),
                       " ".join("x" if row["expect"][key] is None else str(row["expect"][key])
                                for key in outputs.split())))
    yield Case("level", source("clocks/level", revision), inputs, outputs, events)
    for has_data in (False, True):
        name = "async_fifo" if has_data else "event"
        payload = (42,) if has_data else ()
        events = [((0, 1, 0, 0, 0) + payload, "0 0" + (" 00000000" if has_data else ""))]
        # Simultaneous edges. Release in four ticks, send #5, stall #7-8, take #9.
        for tick in range(1, 13):
            valid = tick in (7, 8)
            ready = tick >= 4 and (has_data or tick == 4 or tick >= 11)
            pattern = f"{int(ready)} {int(valid)}"
            if has_data:
                pattern += " 00101010" if valid else " 00000000"
            for clk in (1, 0):
                tx = (clk, 1-clk, 1, int(tick == 5), int(tick >= 9))
                events.append((tx + payload, pattern))
        yield Case(name, source("storage/" + name, revision),
                   "clk_src clk_dst rst_n valid_in ready_out" + (" data_in:8" if has_data else ""),
                   "ready_in valid_out" + (" data_out" if has_data else ""), events)


RAM_INPUTS = "clk rst re raddr:2 we waddr:2 wdata:8 mask:8"
RAM_ARGS = ("-P", "D=3")
READ = "read_old(cells, raddr, re)"


def ram_source(read, mode="sync", *, revision=None):
    text = replace_once(source("storage/ram", revision), READ, read)
    if mode != "sync":
        text = replace_once(text, "rst: bit", "rst: reset")
        text = re.sub(r": (bit|uint\[.*?\])(?=,|\n\))", r": \1 @core", text)
        text = replace_once(text, "sync rising(clk) reset high(rst)",
                            f"domain core = rising(clk) reset {mode} high(rst)\n    sync core")
    return text


def memories(revision=None):
    # Depth three. An out-of-range write is ignored. Low and high halves are written
    # separately. Suppressed reads hold the register. Reset inhibits writes, retaining RAM.
    x, low, full, zero = "xxxxxxxx", "xxxx0101", "10100101", "00000000"
    #                 rst re ra we wa data mask     old  new  now (after edge)
    steps = [
        ((1, 1, 0, 1, 0, 255, 255), zero, zero, x),
        ((0, 1, 0, 1, 0,   5,  15),    x,  low, low),
        ((0, 1, 0, 1, 0, 160, 240),  low, full, full),
        ((0, 0, 0, 0, 0,   0,   0),  low, full, full),
        ((0, 1, 0, 0, 0,   0,   0), full, full, full),
        ((0, 1, 3, 1, 3, 255, 255), zero, zero, zero),
        ((1, 1, 0, 1, 0,   0, 255), zero, zero, full),
        ((0, 1, 0, 0, 0,   0,   0), full, full, full),
    ]
    samples = [((1, 1, 0, 0, 0, 0, 0), zero), ((0, 0, 0, 1, 0, 165, 255), zero),
               ((0, 1, 0, 0, 0, 0, 0), full)]
    for i, read in enumerate((READ, "read_new(cells, raddr, re)", "read_now(cells, raddr)"), 1):
        events = [((0,) + steps[0][0], x)]
        for row in steps:
            events.extend([((clk,) + row[0], row[i]) for clk in (1, 0)])
        # Start on the address hole to avoid unknown output on the first implicit edge.
        now_samples = [((1, 1, 3, 0, 0, 0, 0), zero), ((0, 0, 3, 1, 0, 165, 255), zero), samples[2]]
        yield Case(read.split("(")[0], ram_source(read, revision=revision), RAM_INPUTS, "q", events,
                   now_samples if i == 3 else samples, RAM_ARGS)
    events = []
    # After two held release edges write 0xa5. Reassert reset on a write edge.
    for rst, data, q in ((1, 0, x), (0, 1, x), (0, 2, x), (0, 165, full), (1, 0, full)):
        args = (rst, 1, 0, 1, 0, data, 255)
        if not events:
            events.append(((0,) + args, x))
        events.extend([((clk,) + args, q) for clk in (1, 0)])
    yield Case("released_ram", ram_source("read_now(cells, raddr)", "async_sync", revision=revision),
               RAM_INPUTS, "q", events, args=RAM_ARGS)
    rom = [((0, 1, 0), "00001010"), ((1, 1, 1), full), ((1, 0, 2), "11111111"),
           ((1, 0, 3), zero), ((0, 0, 1), full)]
    yield Case("rom", source("storage/rom", revision), "clk rst addr:2", "q", rom,
               [(tx[1:], q) for tx, q in rom], ("--image", "CODE=rom.hex"))
    # Depth three. Fill, block, simultaneous full exchange and drain across wraparound.
    fifo = [((1, 0, 0, 0), "1 0 00000000 00"),
            ((0, 1, 1, 0), "1 1 00000001 01"), ((0, 1, 2, 0), "1 1 00000001 10"),
            ((0, 1, 3, 0), "0 1 00000001 11"), ((0, 1, 4, 0), "0 1 00000001 11"),
            ((0, 1, 4, 1), "1 1 00000010 11"), ((0, 0, 0, 1), "1 1 00000011 10"),
            ((0, 0, 0, 1), "1 1 00000100 01"), ((0, 0, 0, 1), "1 0 00000000 00")]
    events = [((0,) + fifo[0][0], "x x xxxxxxxx xx")]
    events.extend(((clk,) + tx, q) for tx, q in fifo for clk in (1, 0))
    yield Case("fifo", source("storage/fifo", revision), "clk rst valid_in data_in:8 ready_out",
               "ready_in valid_out data_out used", events, fifo)


def cases():
    yield from clocks(REVISION)
    yield from channels(REVISION)
    yield from memories(REVISION)
