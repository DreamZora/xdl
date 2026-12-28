"""Check coverage, not only the reported worst delays."""
import gzip
import json
import unittest

from . import HERE, audit, check_nets, check_view
from .__main__ import check


class EvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = json.loads(gzip.decompress((HERE/"evidence.json.gz").read_bytes()))["initial"]
        cls.graph = json.loads(cls.files["graph.json"])

    def test_archive(self):
        results = check(HERE)
        for phase, total, targets, negative in (("initial", 617, 108, 84), ("modified", 641, 110, 97)):
            row = results[phase]
            self.assertEqual(row["nets"], total)
            self.assertEqual(len(row["unsupported"]), 10)
            self.assertEqual(row["views"]["tight"]["max"]["negative"], negative)
            for corner in ("fast", "typ", "slow"):
                for mode in ("min", "max"):
                    self.assertEqual(row["views"][corner][mode]["endpoints"], targets)
                    self.assertGreater(float(row["views"][corner][mode]["worst_ns"]), 0)

    def test_clock_omitted_or_pin_changed(self):
        layout = self.files["routed.def"]
        with self.assertRaisesRegex(ValueError, "SPEF nets"):
            check_nets(layout, self.files["partial.spef"])
        with self.assertRaisesRegex(ValueError, "pin mismatch"):
            check_nets(layout, self.files["routed.spef"].replace("*P clk I", "*P rst I"))

    def test_route_violation(self):
        with self.assertRaisesRegex(ValueError, "route DRC"):
            audit({**self.files, "route.drc": "extra violation"}, "initial")

    def test_partial_annotation_and_tight_clock_rejected(self):
        for key, replacement, message in (("typ.log", "partial.log", "annotation"),
                                          ("typ.log", "omitted.log", "annotation"),
                                          ("base.sdc", "tight.sdc", "wrong SDC")):
            with self.subTest(key=key, replacement=replacement), self.assertRaisesRegex(ValueError, message):
                audit({**self.files, key: self.files[replacement]}, "initial")

    def test_incomplete_or_ideal_clock(self):
        for change, message in (("drop", "missing endpoint"), ("clock", "clock not propagated")):
            obj = json.loads(self.files["typ.min.json"])
            if change == "drop":
                obj["checks"].pop()
            else:
                obj["checks"][0]["target_clock_path"][-1]["arrival"] = 0
            with self.assertRaisesRegex(ValueError, message):
                check_view({**self.files, "typ.min.json": json.dumps(obj)}, self.graph, "typ", 617)
