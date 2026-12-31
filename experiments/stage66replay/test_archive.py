"""Offline checks for 66a provenance, image identity, event counts and counterexamples."""
from collections import Counter
import gzip
from hashlib import sha256
import json
import unittest

from ..evidence import read_json
from ..stage60ram import MODEL
from . import ARCHIVE_REVISION, HERE, PCF, SEEDS, expected, stimulus
from .decode import change_mode


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((HERE / "results.json").read_bytes())

    def test_three_images_match_routing_receipts(self):
        routes = read_json(ARCHIVE_REVISION, "experiments/stage66route/results.json")["seeds"]
        images = self.report["images"]
        self.assertEqual(self.report["tools"]["model"], MODEL)
        self.assertEqual(self.report["tools"]["pcf"], sha256(PCF.read_bytes()).hexdigest())
        self.assertEqual(set(images), {f"seed{i}" for i in SEEDS})
        hashes = set()
        for name, pair in images.items():
            raw = gzip.decompress((HERE / (name + ".bin.gz")).read_bytes())
            self.assertEqual(len(raw), 32220)
            normal, fault = pair["nominal"], pair["fault"]
            self.assertEqual(sha256(raw).hexdigest(), normal["files"]["chip.bin"])
            route = normal["route"]
            for k in ("design.asc", "routed.json@YOSYS"):
                self.assertEqual(route["files"][k], routes[name]["files"][k])
            sites = route["sites"]
            self.assertEqual((sites["FF"], sites["CARRY"], sites["LUT"] - len(sites["passthrough"])),
                             (65, 11, 102))
            self.assertEqual(normal["drivers"], fault["drivers"])
            self.assertEqual(normal["drivers"]["strict_exit"], 1)
            self.assertEqual(len(normal["drivers"]["carry_assignments"]), 8)
            self.assertIn(normal["drivers"]["removed_and_detected"], normal["drivers"]["carry_assignments"])
            for mode, result in enumerate((normal, fault)):
                self.assertEqual(result["site"], routes[name]["ram"])
                self.assertEqual((result["read_mode"], result["write_mode"]), (mode, 0))
                hashes.add(result["files"]["chip.bin"])
        self.assertEqual(len(hashes), 6)

    def test_precise_injection(self):
        asc = ".ramt_tile 3 6\n" + ("0" * 42 + "\n") * 16
        new = change_mode(asc, 3, 5)
        self.assertEqual(new.splitlines()[4], "0"*7 + "1" + "0"*34)
        self.assertEqual(sum(a != b for a, b in zip(asc, new, strict=True)), 1)
        with self.assertRaises(ValueError):
            change_mode(new, 3, 5)
        with self.assertRaises(ValueError):
            change_mode(asc, 3, 6)

    def test_events_and_fault(self):
        rows, reference = stimulus()
        self.assertEqual(self.report["reference"], reference)
        clean = self.report["nominal"]
        self.assertEqual(clean["events"], 21248)
        self.assertEqual(clean["checked_pin_bits"], 21243*34 + 24)
        self.assertEqual(clean["changed_events"], 0)
        self.assertIsNone(clean["first"])
        self.assertEqual([r["logical"].count("x") for r in clean["cold"]], [34, 28, 28, 28, 28])
        self.assertTrue(all(r["pins"] == "1" + 33*"0" for r in clean["cold"]))
        fault = self.report["fault"]
        counts = Counter()
        diffs = [(i, row["expect"]["observed"], out["observed"])
                 for row, (i, _, out, _) in zip(rows, expected(rows, True, counts), strict=True)
                 if row["expect"]["observed"] != out["observed"]]
        self.assertEqual(dict(counts), clean["physical"])
        self.assertEqual(fault["physical"], clean["physical"])
        self.assertEqual(fault["changed_events"], len(diffs))
        self.assertEqual((len(diffs), diffs[0]), (17791, (86, 33959, 167)))
        self.assertEqual(fault["first"], dict(event=86, expected=33959, actual=167))
        self.assertEqual(fault["changed_sweep_words"], 256)
        self.assertNotEqual(fault["trace_sha256"], clean["trace_sha256"])
