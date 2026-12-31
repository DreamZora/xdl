"""Standalone Array4 pin test. Run as a module to print Xumi --events JSONL."""
import json
import unittest

from ..oracle import ZERO, pack, unpack


def lanes(values):
    return int.from_bytes(bytes(x & 255 for x in values), "little")


def vectors():
    # Rows shift the west samples right. A new row of sums consumes the
    # preceding row's old sums. Load position counts requests, not clocks.
    def observe(clk, rst_n):
        return dict(inputs=dict(clk=clk, rst_n=rst_n, load_weight=load,
                                weight_col=lanes(weights), act_west=lanes(west)),
                    expect=dict(psum_south=pack(partial, 32) >> 384,
                                dbg_weight=pack(resident, 8), dbg_act=pack(activation, 8),
                                dbg_psum=pack(partial, 32)))

    resident = activation = partial = ZERO
    load, weights, west = 1, (1, 2, 3, 4), (-128, 127, -1, 1)
    yield observe(0, 0)
    yield observe(1, 0)
    for phase, cycles in enumerate((11, 12)):
        if phase:
            # Interrupt after six requests, while column two is selected.
            # A high-level reset pulse must re-arm column zero without an edge.
            resident = activation = partial = ZERO
            yield observe(1, 0)
            yield observe(1, 1)
        loads = 0
        for t in range(cycles):
            if not phase:
                load = int(t in (0, 2, 3, 5, 7, 8))
                weights = (t+1, -t-21, t+41, -t-61)
                west = (127-t, t-128, -2*t, 3*t+1)
            else:
                # A single skewed vector against weights 1..16, row-major.
                load = int(t < 4)
                weights = tuple(4*r+t+1 for r in range(4))
                west = tuple(x if t == 4+r else 0 for r, x in enumerate((2, -3, 4, -5)))
            yield observe(0, 1)
            activation = tuple(activation[i-1] if i % 4 else west[i//4] for i in range(16))
            partial = tuple(activation[i] * resident[i] + (partial[i-4] if i >= 4 else 0)
                            for i in range(16))
            if load:
                resident = tuple(weights[i//4] if i % 4 == loads % 4 else resident[i]
                                 for i in range(16))
                loads += 1
            yield observe(1, 1)


class ArrayChecks(unittest.TestCase):
    def test_pauses_wrap_and_restart(self):
        rows = list(vectors())
        self.assertEqual(len(rows), 50)

        def first_row(event):
            return unpack(rows[event-1]["expect"]["dbg_weight"], 8)[:4]

        self.assertEqual(first_row(6), (1, 0, 0, 0))
        self.assertEqual(first_row(14), (1, 3, 4, 6))
        # Event 18 replaces the first weight. The current product still uses 1.
        self.assertEqual(first_row(18), (8, 3, 4, 6))
        self.assertEqual(unpack(rows[17]["expect"]["dbg_psum"], 32)[0], 120)
        self.assertEqual(first_row(24), (8, 9, 4, 6))
        self.assertNotEqual(rows[23]["expect"]["psum_south"], 0)
        for event in (25, 26, 27):
            self.assertFalse(any(rows[event-1]["expect"].values()))
        self.assertEqual(first_row(28), (1, 0, 0, 0))

    def test_diagonal(self):
        rows = list(vectors())
        for t in range(12):
            south = rows[27 + 2*t]["expect"]["psum_south"]
            expected = (-42, -44, -46, -48)[t-7] if 7 <= t <= 10 else 0
            self.assertEqual(south, (expected & 0xffffffff) << (32*max(0, t-7)))


if __name__ == "__main__":
    for row in vectors():
        print(json.dumps(row, separators=(",", ":")))
