"""Fast offline checks for the path walk and the three independent layout records."""
from decimal import Decimal
from graphlib import CycleError
import json
import unittest

from extensions.ice40.ram import paths
from .__main__ import ARCHIVE


class TestPaths(unittest.TestCase):
    def test_reconvergence(self):
        # Either source can reach D. Only A can reach both reconvergent legs.
        graph = {"X": {"A": 9, "B": 3}, "Y": {"A": 5}, "D": {"X": 4, "Y": 10}}
        best = paths._longest({"A", "B"}, graph)
        self.assertEqual(best["D"], {
            "A": (15, (("Y", 5), ("D", 10))),
            "B": (7, (("X", 3), ("D", 4)))})
        graph["X"]["D"] = 0
        with self.assertRaises(CycleError):
            paths._longest({"A", "B"}, graph)

    def test_unsupported_delays(self):
        for value in ("1:2:3", "12.5:12.5:12.5", "3:3", "-1:-1:-1"):
            with self.assertRaisesRegex(ValueError, "integer ps"):
                paths._ps([value])

    def test_model_and_period(self):
        archive = json.loads(ARCHIVE.read_text())
        self.assertEqual(set(archive), {"41", "42", "43"})
        self.assertEqual(len({row["paths_sha256"] for row in archive.values()}), 3)
        for record in archive.values():
            self.assertEqual(record["matched"], dict(critical=8, endpoints=226, arrivals=248))
            self.assertEqual(len(set(record["rejected"])), 14)
            s = record["summary"]
            self.assertEqual(s["by_kind"], dict(internal=181, cross=2, input=117, output=84))
            for key in ("hold", "pad_delay", "skew"):
                self.assertEqual(s[key], "unverified")
            self.assertEqual(s["ends"], s["constants"] + record["matched"]["endpoints"])
            for clock in s["per_clock"].values():
                self.assertEqual(Decimal(clock["model_max_ps"]) + Decimal(clock["min_slack_ps"]),
                                 Decimal(clock["period_ps"]))
            groups = record["ram_maxima"]
            self.assertEqual(sum(group["pairs"] for group in groups.values()), 66)
            for name, ps in dict(RADDR="203.39", RCLKE="266.511", WADDR="224.431",
                                 WCLKE="266.511", WDATA="161.31", MASK="273.525",
                                 RDATA="2146.12").items():
                row = groups[name]
                model = Decimal(row["model_ps"])
                previous = 2146 if name == "RDATA" else 100
                self.assertEqual(model - row["sdf_ps"], Decimal(ps) - previous)
                if name.startswith("R"):
                    self.assertIsNone(row["slack_ps"])
                else:
                    self.assertEqual(Decimal(row["slack_ps"]) + model, 20000)
            probe = record["wclke_probe"]
            self.assertEqual(probe["sdf_slack_ps"], 1)
            self.assertEqual(Decimal(probe["model_slack_ps"]), Decimal("-165.511"))
            self.assertEqual(probe["period_ps"], groups["WCLKE"]["sdf_ps"] + 1)
