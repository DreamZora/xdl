"""Offline negative controls for the checker, independent of the author's design."""
import unittest

from ..oracle import ports, replay
from . import bitstring, expected, known, observe


class Contract(unittest.TestCase):
    def test_no_short_trace_or_unknown_wildcard(self):
        widths = ports()[1]
        rows, _ = replay()
        trace = [{k: bitstring(v, widths[k]) for k, v in pin.items()} for pin in expected(rows)]
        self.assertIsNone(observe(trace, widths, rows))
        with self.assertRaisesRegex(ValueError, "incomplete"):
            observe(trace[:-1], widths, rows)
        trace[25]["rsp_data"] = "x"*12
        self.assertEqual(observe(trace, widths, rows), [9, "after", "rsp_data", 2265, "x"*12])
        trace[0]["wr_ready"] = "1"
        self.assertEqual(observe(trace, widths, rows), [1, "before", "wr_ready", 0, 1])

    def test_known_bit_masks(self):
        self.assertEqual(known({"tag": dict(value=1, known=3)}, {"tag": 3}), {"tag": "x01"})
        with self.assertRaisesRegex(ValueError, "non-canonical"):
            known({"tag": dict(value=4, known=3)}, {"tag": 3})

    def test_inactive_edge(self):
        rows, _ = replay(True)
        widths = ports(True)[1]
        trace = [{k: bitstring(v, widths[k]) for k, v in pin.items()} for pin in expected(rows)]
        trace[26]["rsp_bypass"] = "0"
        self.assertEqual(observe(trace, widths, rows), [9, "falling", "rsp_bypass", 1, 0])
