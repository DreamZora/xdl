"""Independent lane and write-time checks for Input4 and Result4."""
import argparse
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..oracle import ZERO, pack, unpack
from ..replay import interpret
from .project import EXAMPLES


def event(clk, rst_n, pins, **outputs):
    return dict(inputs=dict(clk=clk, rst_n=rst_n, **pins), expect=outputs)


def input_events():
    """Walk every bit through the transpose and a different bit through B."""
    pins = dict(start=1, a_in=1, b_in=2)
    a = b = 0
    yield event(0, 0, pins, a_buf=0, b_buf=0)
    yield event(1, 0, pins, a_buf=0, b_buf=0)
    for bit in range(128):
        pins = dict(start=1, a_in=1 << bit, b_in=1 << (127 - bit))
        yield event(0, 1, pins, a_buf=a, b_buf=b)
        row, offset = divmod(bit, 32)
        col, lane = divmod(offset, 8)
        a, b = 1 << (32 * col + 8 * row + lane), pins["b_in"]
        yield event(1, 1, pins, a_buf=a, b_buf=b)
        if bit == 63:
            a = b = 0
            yield event(1, 0, pins, a_buf=a, b_buf=b)
            yield event(1, 1, pins, a_buf=a, b_buf=b)
        for clk in (0, 1):
            yield event(clk, 1, dict(start=0, a_in=0, b_in=0), a_buf=a, b_buf=b)


def result_pins(t, south):
    """Controller pins before the edge at age t."""
    phase = 0 if t in (0, 15) else 1 if t < 5 else 2 if t < 12 else 3
    return dict(fsm_state=phase, stream_cyc=t-5 if phase == 2 else 0,
                drain_cyc=t-12 if phase == 3 else 0, done=int(t == 15), psum_south=south)


def result_events():
    """Check normal capture timing, then isolate every bit of the result port."""
    pins = dict(fsm_state=0, stream_cyc=0, drain_cyc=0, done=1, psum_south=1 << 127)
    yield event(0, 0, pins, c_buf=0)
    yield event(1, 0, pins, c_buf=0)
    old = ZERO
    # Overwrite a completed tile, interrupt before the last word, then restart.
    for tile, last in enumerate((15, 14, 15)):
        def tag(t, j):
            return -(1 << 31) + 256 * tile + 4 * t + j

        for t in range(last + 1):
            south = sum((tag(t, j) & 0xffffffff) << (32 * j) for j in range(4))
            pins = result_pins(t, south)
            yield event(0, 1, pins, c_buf=pack(old, 32))
            old = tuple(tag(t, i % 4) if t == 9 + i//4 + i%4 else old[i] for i in range(16))
            yield event(1, 1, pins, c_buf=pack(old, 32))
        if last < 15:
            old = ZERO
            yield event(1, 0, pins, c_buf=0)
            yield event(1, 1, pins, c_buf=0)

    # Four INT8 products cannot distinguish the upper sign bits of a word.
    # Hold a capture slot at the standalone buffer and walk a one through
    # its south lane. Clear that word before selecting the next position.
    yield event(1, 0, pins, c_buf=0)
    yield event(1, 1, pins, c_buf=0)
    visible = 0
    for word in range(16):
        row, col = divmod(word, 4)
        for bit in range(33):
            value = 1 << bit if bit < 32 else 0
            pins = result_pins(9 + row + col, value << (32 * col))
            yield event(0, 1, pins, c_buf=visible)
            visible = value << (32 * word)
            yield event(1, 1, pins, c_buf=visible)


class BufferStimuli(unittest.TestCase):
    def test_bit_permutations(self):
        loads = [row for prev, row in pairwise(input_events())
                 if prev["inputs"]["clk"] == 0 and row["inputs"]["clk"] == 1
                 and row["inputs"]["rst_n"] and row["inputs"]["start"]]
        self.assertEqual(len(loads), 128)
        for pin in ("a_buf", "b_buf"):
            self.assertEqual({r["expect"][pin] for r in loads}, {1 << bit for bit in range(128)})
        self.assertEqual(loads[15]["expect"], dict(a_buf=1 << 39, b_buf=1 << 112))

    def test_diagonals_and_interruption(self):
        words = [unpack(row["expect"]["c_buf"], 32) for row in result_events()]
        changed = [sum(a != b for a, b in zip(words[i-1], words[i])) for i in range(3, 34, 2)]
        self.assertEqual(changed, [0] * 9 + [1, 2, 3, 4, 3, 2, 1])
        self.assertEqual(words[33][-1], -(1 << 31) + 63)
        self.assertEqual(words[63][-1], words[33][-1])
        self.assertEqual(words[64:66], [ZERO, ZERO])
        self.assertEqual(words[97][-1], -(1 << 31) + 575)

    def test_every_result_bit(self):
        rows = list(result_events())
        self.assertEqual(len(rows), 1156)
        hits = []
        for low, high in zip(rows[100::2], rows[101::2], strict=True):
            self.assertEqual(low["inputs"], dict(high["inputs"], clk=0))
            self.assertEqual(high["inputs"]["clk"], 1)
            word = high["expect"]["c_buf"]
            if high["inputs"]["psum_south"]:
                self.assertEqual(high["inputs"]["psum_south"], 1 << (len(hits) % 128))
                hits.append(word)
            else:
                self.assertEqual(word, 0)
        self.assertEqual(hits, [1 << i for i in range(512)])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", required=True, type=Path)
    compiler = parser.parse_args().compiler.resolve(strict=True)
    for top, events in (("Input4", input_events), ("Result4", result_events)):
        with TemporaryDirectory() as directory:
            result = interpret(Path(directory), [compiler, EXAMPLES / f"{top}.xdl"], list(events()), None)
            print(top, result["matched"], "events matched")
