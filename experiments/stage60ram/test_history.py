"""The reference never reads the physical netlist."""
from collections import Counter
import unittest

from . import cycles, events
from ..stage36a.oracle import FULL, word


class History(unittest.TestCase):
    def test_walk_and_reset(self):
        mem = list(map(word, range(256)))
        previous = None
        pending = None
        seen = Counter()
        for name, pins, before, after in cycles():
            self.assertEqual(before, previous)
            ra, wa, mask = pins["raddr"], pins["waddr"], pins["mask"]
            if pending is not None:
                self.assertEqual((name, ra, pins["re"], pins["we"]), ("observe", pending, 1, 0))
                pending = None
            if pins["rst"]:
                self.assertEqual(after, dict(q=0, delayed=0))
            else:
                if pins["we"]:
                    value = (mem[wa] & ~mask) | (pins["wdata"] & mask)
                    if name == "walk":
                        self.assertEqual((mem[wa] ^ value, ra), (mask, wa))
                        seen[wa, mask] += 1
                        pending = wa
                    mem[wa] = value
                self.assertEqual(after, dict(q=mem[ra] if pins["re"] else before["q"], delayed=before["q"]))
            previous = after
        self.assertIsNone(pending)
        self.assertEqual(seen, Counter((row, 1 << lane) for row in range(256) for lane in range(16)))
        self.assertEqual(mem, [word(i) ^ FULL for i in range(256)])

    def test_sampling(self):
        stream = iter(events())
        for step, (_, pins, old, new) in enumerate(cycles(), 1):
            for clk, value in ((0, old), (1, new), (0, new)):
                row = dict(inputs=dict(pins, clk=clk))
                if value is not None:
                    row["expect"] = value
                self.assertEqual(next(stream), row)
        self.assertEqual(step, 9546)
        self.assertIsNone(next(stream, None))
