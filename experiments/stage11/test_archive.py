"""Offline checks for stale target, map, path, clock and placement evidence."""
import gzip
import json
import unittest

from .__main__ import HERE, check_scene, summarize, verify
from .audit import pinout


class Archive(unittest.TestCase):
    def setUp(self):
        self.c = json.loads(gzip.decompress((HERE/"evidence.json.gz").read_bytes()))
        self.scene = self.c["scenes"]["40"]
        self.route = self.scene["L3"]

    def test_replay(self):
        result = verify(HERE)
        self.assertEqual(result["periods_ns"]["40"]["L3"]["delay_ps"], 6423)
        self.assertEqual(result["periods_ns"]["2"]["L3"]["slack_ps"], -4423)

    def test_stale_map(self):
        self.scene["map"] = self.c["scenes"]["2"]["map"]
        with self.assertRaisesRegex(ValueError, "timing map"):
            check_scene(self.c, 40)

    def test_stale_clock_report(self):
        self.route["report"] = self.c["scenes"]["2"]["L3"]["report"]
        with self.assertRaisesRegex(ValueError, "clock constraint"):
            check_scene(self.c, 40)

    def test_wrong_model(self):
        lock = self.c["manifest"]["target"]["packages"]
        lock["ice40-hx1k"]["config"]["speed"] = "LP"
        with self.assertRaisesRegex(ValueError, "target model"):
            summarize(self.c)

    def test_wrong_pinout(self):
        with self.assertRaisesRegex(ValueError, "pin assignment"):
            pinout(self.c["pcf"].split("\n", 1)[1])
        self.c["bels"]["clk"] = self.c["bels"]["rst"]
        with self.assertRaisesRegex(ValueError, "physical pins"):
            check_scene(self.c, 40)

    def test_wrong_instance(self):
        key = self.scene["map"]["paths"]["UartTx.queue"]
        self.scene["map"]["definitions"][key]["signals"]["front"]["source"]["line"] += 1
        with self.assertRaisesRegex(ValueError, "source attribution"):
            check_scene(self.c, 40)

    def test_incomplete_coverage(self):
        self.route["report"]["detailed_net_timings"].clear()
        with self.assertRaisesRegex(ValueError, "endpoint"):
            check_scene(self.c, 40)

    def test_wrong_resource(self):
        self.route["report"]["utilization"]["SB_IO"]["used"] -= 1
        with self.assertRaisesRegex(ValueError, "physical resource"):
            check_scene(self.c, 40)
