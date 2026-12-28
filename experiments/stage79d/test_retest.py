from unittest import TestCase
import json

from . import collect, HERE, read
from ..stage79a import issues
from ..stage79events.report import exclude


class Windows(TestCase):
    def test_summary(self):
        result = collect()
        self.assertEqual(result, json.loads((HERE/"summary.json").read_bytes()))
        for row in result["events"]["windows"]:
            self.assertFalse(row["excluded"])
            self.assertEqual(row["comparisons"]["session"]["faster"], 12)
            self.assertEqual(row["comparisons"]["kernel"]["direction"], "uncertain")
        self.assertFalse(result["output"][0]["excluded"])
        self.assertEqual(result["output"][1]["excluded"], ["core-occupancy"])

    def test_environment(self):
        for name, check in (("events", exclude), ("output", issues)):
            row = read(HERE/name/"1.json.gz")
            sample = row["samples"][0]
            sample["load1"] = 8
            self.assertIn("host-load", check(row))
            sample["processes"] = {"make": 1}
            self.assertIn("concurrent-tools-or-unreadable", check(row))
