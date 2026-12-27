"""Offline checks of the independent oracle, frozen first attempt and archived hardware."""
from collections import Counter
from hashlib import sha256
from itertools import product
import json
import unittest

from ...stage8b.storage.rtl import bits
from . import Case, FAULTS, ROOT, SOURCE
from .migrate import expand
from .oracle import rows


class Holdout(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.trace = list(rows())
        cls.first = json.loads((ROOT / "first.json").read_text())
        cls.report = json.loads((ROOT / "results.json").read_text())

    def test_same_cycle_return_reset_and_retained_tag(self):
        self.assertIsNone(self.trace[0]["before"])
        for i, expected in enumerate([
            (0, 0, 0, 0), (3, 0, 17, 0), (3, 3, 17, 0xa5),
            (0, 0, 17, 0), (1, 0, 25, 0), (2, 3, 65, 0x75),
            (0, 0, 0, 0), (3, 0, 17, 0), (0, 3, 0, 0x78),
        ]):
            after = self.trace[i]["after"]
            self.assertEqual(tuple(after[k]["value"] for k in Case.ports[1]), expected)
            self.assertEqual(after["tokens"]["known"], 0xf5 if i == 2 else 0xff)
        self.assertEqual(self.trace[-1]["after"]["held"]["value"], 0)

    def test_coverage_and_ownership(self):
        self.assertEqual(len(self.trace), 2062)
        covered = set()
        for row in self.trace:
            p = row["inputs"]
            prev = row["before"]
            now = row["after"]
            if p["issue"] == p["retire"] == 3 and not p["rst"]:
                covered.add((p["slot_a"], p["slot_b"], p["id_a"], p["id_b"]))
            if p["rst"]:
                self.assertEqual(sum(x["value"] for x in now.values()), 0)
                continue
            for owner, mask in ((1, 15), (2, 112)):
                count = (prev["held"]["value"] & mask).bit_count()
                count += bool(now["issued"]["value"] & owner)
                count -= bool(now["freed"]["value"] & owner)
                self.assertEqual((now["held"]["value"] & mask).bit_count(), count)
        self.assertEqual(covered, set(product(range(4), range(4), range(8), range(8))))
        self.assertEqual(Counter(r["after"]["tokens"]["known"] for r in self.trace), {255: 2061, 245: 1})

    def test_first_migration(self):
        self.assertEqual(sha256(json.dumps(self.trace, sort_keys=True).encode()).hexdigest(),
                         self.first["rows_sha256"])
        source, origins = expand()
        self.assertEqual(source.encode(), SOURCE.read_bytes())
        self.assertEqual(len(origins), 13)
        self.assertEqual(origins, self.first["fragments"])
        self.assertEqual(self.first["plan"]["error"], "KeyError")
        self.assertEqual(self.first["unequal"]["error"], "ValueError")
        self.assertIsNone(self.first["observation_first_difference"])

    def test_archive_faults_and_budget(self):
        cases = self.report["cases"]
        self.assertEqual(set(cases), {"base", *FAULTS})
        self.assertEqual(self.report["samples"], len(self.trace))
        self.assertIn("E_RAM: duplicate read port for notes_b", self.report["duplicate"])
        self.assertIn("E_TARGET", self.report["orc"])
        for key, record in cases.items():
            self.assertEqual(record["estimate"], self.first["resources"])
            plain = record["events"]["plain"]["first"]
            first = record["events"]["bits"]["first"]
            if key == "base":
                self.assertIsNone(first)
                self.assertIsNone(plain)
            else:
                old, _, expected = FAULTS[key]
                self.assertIn(old, SOURCE.read_text().splitlines()[record["edited_line"] - 1])
                name = first["pin"]
                width = Case.ports[1][name]
                self.assertEqual((first["sample"], first["phase"], name,
                                  bits(first["expected"], width), bits(first["actual"], width)), expected)
                self.assertEqual(plain is None, key == "lost_bit")
                if key == "other_source":
                    self.assertEqual(plain["sample"], 6)
            hw = record["synthesis"]
            self.assertEqual(hw["estimated"], 47)
            self.assertEqual(set(hw["measured"]), {"sv", "v", "rtlil", "gates"})
            for target, counts in hw["measured"].items():
                n = 0 if target == "gates" else 2
                self.assertEqual((counts["raw_read_ports"], counts["raw_write_ports"]), (n, n))
                self.assertEqual(counts["raw_flops"] + counts["raw_memory_bits"], 47)
                self.assertEqual(counts["mapped_flops"], 47)
