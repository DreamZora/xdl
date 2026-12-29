"""Offline first-draft, trace coverage and synthesis archive checks."""
from hashlib import sha256
import json
import unittest

from . import oracle
from .__main__ import ARCHIVE, FORMATS, circuits, verify_seal


class HoldTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.vectors, cls.faults = verify_seal()
        cls.result = json.loads(ARCHIVE.read_text())

    def test_trace_and_registered_failures(self):
        self.assertEqual(len(self.vectors.splitlines()), 10456)
        self.assertEqual(self.result["samples"], 10456)
        self.assertEqual(self.result["verified_faults"], self.faults)
        self.assertEqual(self.result["range_diagnostic"], "E_CONSTRAINT")
        for name in ("mask_bit", "half_up"):
            self.assertEqual(self.faults[name]["sample"], 5)
        for name in ("short", "free_run"):
            self.assertEqual(self.faults[name]["sample"], 4)
        # Different faults can have an identical first bad cycle. Check
        # that the independent full traces still separate all four.
        fingerprints = set()
        for name in oracle.FAULTS:
            outputs = [r["expect"] for r in oracle.rows(name)]
            fingerprints.add(sha256(json.dumps(outputs, sort_keys=True).encode()).hexdigest())
        self.assertEqual(len(fingerprints), 4)

    def test_coverage_and_edges(self):
        rows = list(oracle.rows())
        requests = [r["inputs"] for r in rows if r["inputs"]["offer"] and
                    r["inputs"]["step_en"] and not r["inputs"]["rst"]]
        self.assertEqual(len(requests), 10246)
        self.assertEqual({r["sample"] for r in requests}, set(range(2048)))
        self.assertEqual({r["allow"] for r in requests}, set(range(8192)))
        self.assertEqual(sum(oracle.packet(r) < 8192 for r in requests), 208)
        self.assertEqual(sum(r["expect"]["done"] and r["inputs"]["step_en"]
                             for r in rows), 10244)
        self.assertEqual(rows[4]["expect"], dict(done=1, report=9984))
        self.assertEqual(rows[5]["expect"], rows[4]["expect"])
        self.assertEqual(rows[9]["before"]["done"], 1)
        self.assertEqual(rows[9]["expect"], dict(done=0, report=0))
        self.assertEqual(rows[-1]["expect"], dict(done=0, report=0))
        cases = {8: 0, 24: 2, 2024: 254, 2040: 0, 1023: 64, 1024: 192}
        for code, result in cases.items():
            pins = dict(sample=code, probe=0, suspect=0, prior=0, allow=8191)
            self.assertEqual(oracle.packet(pins) % 256, result)

    def test_all_edits_and_formats(self):
        archive = self.result["cases"]
        self.assertEqual(set(archive), {name for name, _, _ in circuits()})
        for name, text, notices in circuits():
            case = archive[name]
            self.assertEqual(case["source"], sha256(text.encode()).hexdigest())
            self.assertEqual(case["notices"], notices)
            self.assertEqual(set(case["hardware"]), set(FORMATS))
            for resources in case["hardware"].values():
                self.assertEqual(resources["ff_bits"], 45)
                self.assertGreater(resources["generic"], resources["ff_bits"])
                self.assertGreater(resources["lut4"], 0)
        for fmt in FORMATS:
            cells = {k: record["hardware"][fmt]["generic"] for k, record in archive.items()}
            self.assertEqual(cells["delay"], cells["direct"])
            self.assertEqual(cells["mask"] - cells["direct"], 26)
            self.assertLess(cells["round"], cells["direct"])
            self.assertEqual(cells["equal_bits"] - cells["direct"], 13)
            self.assertEqual(cells["equal_bits_and_delta"] - cells["equal_bits"], 13)
            self.assertEqual(archive["mask"]["hardware"][fmt],
                             archive["equal_bits_and_delta"]["hardware"][fmt])
            self.assertEqual(archive["delay"]["hardware"][fmt]["cones"],
                             archive["direct"]["hardware"][fmt]["cones"])
