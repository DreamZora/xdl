"""Offline stale target and incomplete report mutations."""
import gzip
import json
import unittest

from .__main__ import verify
from .review import summarize
from .route import HERE


class Review(unittest.TestCase):
    def setUp(self):
        self.d = json.loads(gzip.decompress((HERE/"uart.json.gz").read_bytes()))

    def test_switch(self):
        ecp5 = verify(HERE, "uart")
        hx = ecp5["uart_baseline"]
        self.assertEqual(ecp5["clocks"]["clk"]["registers"], hx["registers"])
        self.assertNotEqual(ecp5["target"]["device"], hx["device"])
        self.d["target"]["selected"]["device"] = hx["device"]
        with self.assertRaisesRegex(ValueError, "target selection"):
            summarize(self.d, "uart")

    def test_wrong_target(self):
        self.d["settings"]["arch.type"] = "hx1k"
        with self.assertRaisesRegex(ValueError, "wrong device"):
            summarize(self.d, "uart")

    def test_pin(self):
        self.d["io"]["tx"]["site"] = "M1"
        with self.assertRaisesRegex(ValueError, "pin assignment"):
            summarize(self.d, "uart")

    def test_unconstrained(self):
        self.d["report"]["fmax"].clear()
        with self.assertRaisesRegex(ValueError, "clock"):
            summarize(self.d, "uart")

    def test_path(self):
        self.d["report"]["critical_paths"].clear()
        with self.assertRaisesRegex(ValueError, "timing"):
            summarize(self.d, "uart")

    def test_wrong_source(self):
        self.d["mapping"]["definitions"]["UartTx"]["signals"]["phase"]["source"]["line"] += 1
        with self.assertRaisesRegex(ValueError, "source"):
            summarize(self.d, "uart")
