from itertools import product
import unittest

from .paths import CHAINS, CLOCK, CROSSINGS, SIDES, STATE, columns, expected, local


class RestartSupport(unittest.TestCase):
    def test_bit_positions(self):
        rows = list(columns(6))
        for i, row in enumerate(rows):
            self.assertEqual([(row >> k) & 1 for k in range(64)], [(k >> i) & 1 for k in range(64)])

    def test_hold_issue_and_queue(self):
        for count, offer, equal, stop in product(range(4), range(2), range(2), range(2)):
            values = (count & 1, count >> 1, 0, 0, 1-equal, 0, 0, 0, *([0]*7), 0, offer, stop, 0, 0, 0)
            low, high, sent, *_ = local("tx", values)
            push = count != 3 and offer and not stop
            pop = count != 0 and equal and not stop
            self.assertEqual((low & 1) + 2*(high & 1), count + push - pop)
            self.assertEqual(sent & 1, pop)

    def test_support(self):
        pairs = expected()
        self.assertEqual(len(pairs), 201)
        self.assertEqual(len(CROSSINGS), 6)
        for a, b, c in CHAINS:
            self.assertIn((a, b), pairs)
            self.assertIn((b, c), pairs)
            self.assertNotEqual(CLOCK[a], CLOCK[b])
            self.assertEqual(CLOCK[b], CLOCK[c])
        for side, size, fanout in zip(SIDES, (15, 13), (10, 8)):
            self.assertEqual({b for a, b in pairs if a == side+"_rst"}, set(STATE[side]))
            self.assertEqual(len(STATE[side]), size)
            self.assertEqual(sum(a == side+"_restart" for a, b in pairs), fanout)
