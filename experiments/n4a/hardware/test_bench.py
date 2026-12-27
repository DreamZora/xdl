from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from .bench import check_log, freeze, packed


class Bench(unittest.TestCase):
    def test_packet(self):
        out = {"valid": 1, "data": 3, "m1_awready": 1}
        ports = SimpleNamespace(name="PollSoc", inputs=dict(clk=1, rst=1, scan=1, scan_addr=2),
                                outputs=out)
        reset = dict(rst=1, scan=0, scan_addr=0)
        idle = dict(valid=0, data=0, m1_awready=1)
        active = dict(valid=1, data=5, m1_awready=1)
        ports.vectors = [(reset, idle, None), (dict(reset, rst=0), active, idle),
                         (dict(reset, scan=1), idle, active)]
        with TemporaryDirectory() as tmp:
            record = freeze(Path(tmp), ports)
            self.assertEqual((record["phases"], record["omitted"]), (5, ["m1_awready"]))
            self.assertEqual((Path(tmp)/"trace.hex").read_text(), "800\n00d\ncd0\n")
            ports.vectors[-1][0]["scan_addr"] = 2
            with self.assertRaisesRegex(ValueError, "bad reset scan"):
                freeze(Path(tmp), ports)

    def test_failure(self):
        for value in (True, -1, 8, None):
            with self.assertRaises(ValueError):
                packed(dict(v=3), dict(v=value))
        outputs = dict(ready=1, value=3)
        check_log("PASS 6\n", outputs, 6)
        with self.assertRaisesRegex(ValueError, "4 before value: expected 010, got 0x0"):
            check_log("FAIL 4 before 1010 10x0", outputs, 6)
        for line in ("PASS 5", "FAIL", "", "PASS 6\nPASS 6"):
            with self.assertRaises(ValueError):
                check_log(line, outputs, 6)
