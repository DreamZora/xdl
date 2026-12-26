"""Exercise the full-pin contract without requiring Verilator."""
import unittest

from .upstream import INPUTS, OUTPUTS, compare, stimulus


class UpstreamTrace(unittest.TestCase):
    def setUp(self):
        pins = dict.fromkeys(INPUTS, 0)
        outputs = dict.fromkeys(OUTPUTS, 0)
        self.rows = [dict(inputs=pins, expect=outputs),
                     dict(inputs=dict(pins, clk=1, rst_n=1, start=1, b_in=1 << 127),
                          expect=dict(outputs, dbg_fsm_state=1))]
        # Independent column order and widths for the SV adapter.
        byte_grid, word_grid = "0" * 32, "0" * 128
        tail = [byte_grid, byte_grid, word_grid, "00000000", byte_grid]
        self.low = ["1", "0", "0", "0", byte_grid, byte_grid, word_grid, "0", "0", *tail]
        self.high = ["2", "1", "1", "1", byte_grid, "8" + "0"*31, word_grid, "0", "1", *tail]

    def lines(self):
        return [" ".join(self.low), " ".join(self.high), "DONE"]

    def test_pins_and_order(self):
        self.assertEqual(stimulus(self.rows), "0 0 0 0 0\n1 1 1 0 8" + "0"*31 + "\n")
        compare(self.rows, self.lines())
        lines = self.lines()
        for bad in (lines[:-1], lines[1:], lines + ["DONE"], [lines[1], lines[0], "DONE"]):
            with self.assertRaises(ValueError):
                compare(self.rows, bad)
        self.high[5] = self.low[5]
        with self.assertRaisesRegex(ValueError, "stimulus changed: event 2 b_in"):
            compare(self.rows, self.lines())

    def test_debug_mismatch_and_corrupt_tail(self):
        self.low[11] = "8" + "0"*127
        self.high[8] = "0"
        with self.assertRaisesRegex(ValueError, "event 1 dbg_psum expected=0 actual=8"):
            compare(self.rows, self.lines())
        for bad in ("x", "8", "01"):
            self.high[8] = bad
            with self.assertRaisesRegex(ValueError, "bad upstream event 2 dbg_fsm_state"):
                compare(self.rows, self.lines())

    def test_reject_unrepresentable_stimulus_and_expectations(self):
        for key, pin, bad in (("inputs", "a_in", 1 << 128), ("inputs", "start", True),
                              ("expect", "dbg_weight", -1), ("expect", "c_buf", 1 << 512)):
            row = self.rows[1]
            changed = {**row, key: {**row[key], pin: bad}}
            with self.assertRaisesRegex(ValueError, pin):
                stimulus([self.rows[0], changed])
        with self.assertRaisesRegex(ValueError, "clock low"):
            stimulus(self.rows[1:])
        del self.rows[1]["expect"]["dbg_south"]
        with self.assertRaisesRegex(ValueError, "missing or extra"):
            stimulus(self.rows)
