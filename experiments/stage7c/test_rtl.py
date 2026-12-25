import unittest
from unittest.mock import patch

from .rtl import FIFO, check_structure, parse_trace, replay


class TestRtl(unittest.TestCase):
    def test_only_initial_pre_reset_pins_may_be_unknown(self):
        valid = "1 xx11\n2 1100\nDONE\n"
        self.assertEqual(parse_trace(valid, 2), [(None, None, 1, 1), (1, 1, 0, 0)])
        for bad in ("1 xx1z", "1 xxx1", "2 x100", "2 1z00", "2 11x0", "2 110z"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_trace(valid.replace("1 xx11" if bad[0] == "1" else "2 1100", bad), 2)

    def test_reject_dropped_reordered_or_extra_samples(self):
        for trace in ("1 xx10\nDONE", "2 xx10\n1 1111\nDONE", "1 xx10\n1 1111\nDONE",
                      "1 xx10\n2 1111", "1 xx10\n2 1111\n3 1111\nDONE", "1 xx10\n2 1111\nFAIL"):
            with self.subTest(trace=trace), self.assertRaises(ValueError):
                parse_trace(trace, 2)

    def test_mapped_replay_detects_changed_hardware(self):
        with (patch("experiments.stage7c.rtl.prepare"),
              patch("experiments.stage7c.rtl.write_dut"),
              patch("experiments.stage7c.rtl.synthesize", return_value={}),
              patch("experiments.stage7c.rtl.simulate",
                    side_effect=[[(None, None, 1, 1)], [(None, None, 1, 0)]])):
            with self.assertRaisesRegex(ValueError, "mapped sample 1 differs"):
                replay(None, "", "sv", [dict(rst=1)])

    def test_reset_required(self):
        with self.assertRaisesRegex(ValueError, "reset"):
            replay(None, "", "v", [dict(rst=0, valid_in=1, data_in=1)])

    def test_wrong_clock_despite_correct_port_widths_and_hierarchy(self):
        def pins(names, direction):
            return {n: dict(direction=direction, bits=list(range(i, i + width)))
                    for i, (n, width) in enumerate(names.items(), start=2)}

        common = pins(dict(clk=1, rst=1, valid_in=1, data_in=8), "input")
        queue = dict(type=FIFO, connections=dict(clk=[2], rst=[3]))
        modules = {
            "UartTx": dict(ports=common | pins(dict(ready_in=1, tx=1), "output"),
                           cells={"queue": queue}),
            FIFO: dict(ports=common | pins(dict(ready_out=1), "input") |
                       pins(dict(ready_in=1, valid_out=1, data_out=8), "output"), cells={}),
        }
        check_structure(modules)
        queue["connections"]["clk"] = [4]
        with self.assertRaisesRegex(ValueError, "queue.clk"):
            check_structure(modules)
