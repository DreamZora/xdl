"""Enabled delays at a module boundary and in two different caller contracts."""
from dataclasses import dataclass
from itertools import product
from pathlib import Path

from experiments.example_history import ROOT as HISTORY
from experiments.sortnet import oracle as sort
from experiments.stage62flow import events as frame_events
from experiments.stage78lang import require, word

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
LIBRARY = HERE.parent / "candidate"
REPORT = HERE / "results.json"


@dataclass
class Case:
    name: str
    top: str
    source: str
    inputs: dict
    outputs: dict
    params: dict
    rows: list
    counts: dict
    notice: bool = False
    deps: tuple = ()


def sequences(width, depth):
    """Cover all 4^N register combinations for a one-bit line, including stale data."""
    if width == 1:
        for prefix in product(tuple(product(range(2), repeat=2)), repeat=depth):
            for change in product(range(2), repeat=4):
                yield (1, 0, 0, 0)
                for valid, data in prefix:
                    yield (0, 1, valid, data)
                yield change
                for _ in range(depth):
                    yield (0, 1, 0, 1)
        return
    mask = (1 << width) - 1
    yield (1, 1, 1, mask)
    for i in range(width + depth):
        yield (0, 1, 1, 1 << (i % width))
        if i % 3 == 0:
            yield (0, 0, 0, mask)
            yield (0, 0, 1, mask)
    yield (1, 0, 1, mask)
    yield (0, 1, 1, mask)
    for _ in range(depth):
        yield (0, 1, 0, mask)


def probe(width, depth):
    # Only valid tokens have delivery dates. Stalls do not age any token.
    state = {"valid_out": "x", "data_out": "x" * width}
    rows, due = [], {}
    now = accepted = visible = cancelled = stalls = 0
    for rst, advance, valid, data in sequences(width, depth):
        pins = dict(clk=0, rst=rst, advance=advance, valid_in=valid, data_in=data)
        rows.append((pins, state))
        if rst:
            cancelled += len(due)
            due.clear()
            state = dict(valid_out="0", data_out="0" * width)
        elif advance:
            now += 1
            if valid:
                accepted += 1
                due[now + depth - 1] = data
            present = now in due
            visible += present
            state = dict(valid_out=str(int(present)), data_out=word(due.pop(now, 0), width))
        else:
            stalls += 1
        rows.append((dict(pins, clk=1), state))
    require(not due and accepted == visible + cancelled, "incomplete line drain")
    return Case(f"probe-{width}-{depth}", "DelayProbe", (HERE / "DelayProbe.xum").read_text(),
                dict(clk=1, rst=1, advance=1, valid_in=1, data_in=width), dict(valid_out=1, data_out=width),
                dict(W=width, N=depth), rows, dict(accepted=accepted, visible=visible,
                cancelled=cancelled, stalls=stalls), notice=(width, depth) != (8, 2))


def frame(form, depth):
    events, counters = frame_events(depth)
    rows = [(pins, dict(ready_in=v[0], valid_out=v[1], tag=v[2:])) for pins, v in events]
    source = (HISTORY / "examples/stage62flow" / form / "FrameTags.xdl").read_text()
    return Case(f"frame-{form}-{depth}", "FrameTags", source,
                dict(clk=1, rst=1, valid_in=1, last=1, consume=1),
                dict(ready_in=1, valid_out=1, tag=5), dict(N=depth), rows, counters,
                notice=form != "explicit")


def replace(text, old, new):
    require(text.count(old) == 1, ("missing or ambiguous edit", old))
    return text.replace(old, new)


def sideband(source, simplify):
    """Align packet lengths with the original three sorting stages, leaving the network intact."""
    for i in (1, 2, 3):
        source = replace(source, f"        reg valid{i}: bit = 0\n        reg size{i}: uint[4] = 0\n", "")
        prev = "_in" if i == 1 else str(i - 1)
        source = replace(source, f"        next valid{i} = valid{prev}\n        next size{i} = size{prev}\n", "")
    source = replace(source, "        // Layer 1,", """        inst length = Q.XDelay[W = 4, N = 3](clk = clk, rst = rst, advance = 1,
            valid_in = valid_in, data_in = size_in)
        let valid3 = length.valid_out
        let size3 = length.data_out

        // Layer 1,""")
    source = "import std.queues as Q\n" + source
    if not simplify:
        return source
    # A bubble already has size zero. Preserve valid_out for genuine empty packets.
    source = replace(source, "drive size_out = valid3 ? size3 : 0", "drive size_out = size3")
    for i in range(8):
        source = replace(source, f"valid3 & (size3 > {i})", f"size3 > {i}")
    return source


def explicit_mask(source):
    """Price the same shared zero-on-bubble mask without using the library."""
    source = replace(source, "        let out0 =", "        let visible = valid3 ? size3 : 0\n        let out0 =")
    source = replace(source, "drive size_out = valid3 ? size3 : 0", "drive size_out = visible")
    for i in range(8):
        source = replace(source, f"valid3 & (size3 > {i})", f"visible > {i}")
    return source


def sorter(form):
    packets, counts = sort.suite()
    rows = []
    for i, (pins, after, before) in enumerate(packets):
        for clk, state in enumerate((before, after)):
            bits = {name: word(state[name], w) if i or clk else "x" * w for name, w in sort.OUTPUTS.items()}
            rows.append((dict(clk=clk, **pins), bits))
    # The recorded dependency list belongs to the original sorter experiment.
    source, *deps = (HISTORY / "examples/sortnet" / name
                     for name in ("Sort8.xdl", "Record.xdl", "Exchange.xdl"))
    text = source.read_text()
    packed = form in ("direct", "packed")
    if packed:
        text = sideband(text, form == "packed")
    elif form == "mask":
        text = explicit_mask(text)
    return Case(f"sort-{form}", "Sort8", text,
                dict(clk=1, **sort.INPUTS), sort.OUTPUTS, {}, rows, counts, packed, tuple(deps))


def cases():
    for width, depth in ((1, 1), (1, 2), (1, 3), (8, 2), (3, 5), (65, 2)):
        yield probe(width, depth)
    for depth in range(1, 5):
        for form in ("explicit", "packed", "generated"):
            yield frame(form, depth)
    for form in ("explicit", "direct", "mask", "packed"):
        yield sorter(form)
