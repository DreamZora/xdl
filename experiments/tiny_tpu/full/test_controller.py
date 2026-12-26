"""Check Controller4 by elapsed slot, including pulses outside the N0 workload."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..replay import interpret
from .project import EXAMPLES


def expected(t, a, b):
    """Byte arrays at the buffer ports. Time 0 is the accepted start edge."""
    loading, streaming, draining = 0 <= t < 4, 4 <= t < 11, 11 <= t < 14
    west = bytearray(4)
    for i in range(16):
        row, col = divmod(i, 4)
        if 4 + row + col == t:
            west[row] = a[i]
    return dict(load_weight=int(loading),
                weight_col=int.from_bytes(b[t::4], "little") if loading else 0,
                act_west=int.from_bytes(west, "little"),
                stream_cyc=t - 4 if streaming else 0, drain_cyc=t - 11 if draining else 0,
                fsm_state=1 if loading else 2 if streaming else 3 if draining else 0,
                done=int(t == 14))


def vectors():
    # Buffer outputs are independent inputs here. Change them on each falling
    # edge to catch accidental extra latches or a missing combinational path.
    def event(clk, rst_n, start, age, n):
        a = bytes(range(1+n, 17+n))
        b = bytes(range(128+n, 144+n))
        return dict(inputs=dict(clk=clk, rst_n=rst_n, start=start,
                                a_buf=int.from_bytes(a, "little"),
                                b_buf=int.from_bytes(b, "little")),
                    expect=expected(age, a, b))

    yield event(0, 0, 1, -1, 0)
    yield event(1, 0, 1, -1, 0)
    age = -1
    # Launch the final run on the rising edge just after done.
    for run, last in enumerate((2, 7, 12, 14, 14, 16)):
        for t in range(last + 1):
            # Only the controller ignores a busy start. Input capture is separate.
            start = int(t in (0, 2, 5, 13))
            n = run * 17 + t
            yield event(0, 1, start, age, n)
            yield event(1, 1, start, t, n)
            age = t
        if run < 4:  # Abort in load, stream, drain and the done pulse.
            age = -1
            yield event(1, 0, 1, age, n)
            yield event(1, 1, 1, age, n)


class Controller(unittest.TestCase):
    def test_columns_and_diagonals(self):
        a = bytes(range(1, 17))
        b = bytes(range(128, 144))
        slots = [expected(t, a, b) for t in range(16)]
        self.assertEqual([s["weight_col"] for s in slots],
                         [0x8c888480, 0x8d898581, 0x8e8a8682, 0x8f8b8783] + [0]*12)
        self.assertEqual([s["act_west"] for s in slots],
                         [0]*4 + [1, 0x0502, 0x090603, 0x0d0a0704,
                                  0x0e0b0800, 0x0f0c0000, 0x10000000] + [0]*5)
        self.assertEqual([s["fsm_state"] for s in slots], [1]*4 + [2]*7 + [3]*3 + [0]*2)
        self.assertEqual([s["done"] for s in slots], [0]*14 + [1, 0])

    def test_async_reset_and_relaunch(self):
        rows = list(vectors())
        pulses = [i for i, row in enumerate(rows) if i > 1 and not row["inputs"]["rst_n"]]
        self.assertEqual([rows[i-1]["expect"]["fsm_state"] for i in pulses], [1, 2, 3, 0])
        self.assertEqual(rows[pulses[-1]-1]["expect"]["done"], 1)
        for i in pulses:
            self.assertEqual([r["inputs"]["clk"] for r in rows[i-1:i+2]], [1, 1, 1])
            self.assertTrue(all(not any(r["expect"].values()) for r in rows[i:i+3]))
            self.assertEqual(rows[i+3]["expect"]["load_weight"], 1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", required=True, type=Path)
    args = parser.parse_args()
    command = [args.compiler.resolve(strict=True), EXAMPLES / "Controller4.xdl"]
    with TemporaryDirectory() as temp:
        result = interpret(Path(temp), command, list(vectors()), None)
        print("Controller4", result["matched"], "events matched")
