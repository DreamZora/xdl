"""Offline audit of the seal, the scope of the migration and recorded observations."""

from itertools import product
import json
import unittest

from .__main__ import ARMS, FORMATS, HERE, FILE, MUTATIONS, SEAL, sealed
from .oracle import difference, reference


class Contract(unittest.TestCase):
    def test_independent_segments_and_hold(self):
        rows = reference()
        self.assertEqual(len(rows), 1812)
        # The simultaneous write at the boundary must not replace the old six.
        self.assertEqual(rows[2][1], dict(segments=0x7d, select_digit=0))
        self.assertEqual(rows[4][1], dict(segments=0x7d, select_digit=1))
        self.assertEqual(rows[7][1], dict(segments=0x06, select_digit=2))
        self.assertEqual(rows[8][1], dict(segments=0x66, select_digit=0))
        for i, (pins, after, before) in enumerate(rows):
            if i:
                self.assertEqual(before, rows[i-1][1])
            self.assertIn(after["select_digit"], (0, 1, 2))
            if pins["rst"]:
                self.assertEqual(after, dict(segments=0, select_digit=0))
            elif not pins["advance"]:
                self.assertEqual(before, after)
            elif after["select_digit"]:
                self.assertEqual(before["select_digit"], 0)
                self.assertEqual(after["segments"], before["segments"])

    def test_complete_sweep(self):
        # A second encoding checks the independent reference's segment names.
        codes = bytes.fromhex("3f 06 5b 4f 66 6d 7d 07 7f 6f 77 7c 39 5e 79 71")
        rows = reference()
        seen = set()
        for offset in range(11, 11+256*5, 5):
            word = rows[offset][0]["word"]
            for side in range(2):
                digit = (word >> (4*side)) & 15
                enabled, point = (word >> (10+side)) & 1, (word >> (8+side)) & 1
                seen.add((side, digit, enabled, point))
                for active in range(2):
                    out = rows[offset+1+side*2+active][1]
                    self.assertEqual(out["segments"], (codes[digit] + 128*point) * enabled)
                    self.assertEqual(out["select_digit"], active * enabled * (1 << side))
        self.assertEqual(seen, set(product(range(2), range(16), range(2), range(2))))

    def test_only_local_types_changed(self):
        source = (HERE / "baseline" / FILE).read_text()
        for old, new in (("        let zero7 = slice(frame, 6, 0) & 0\n", ""),
                         ("        let zero2 = slot & 0\n", ""),
                         ("zero7 | 121", "121"), ("zero2 | 1", "1"),
                         ("let glyph =", "let glyph: uint[7] ="),
                         ("let selected =", "let selected: uint[2] =")):
            self.assertEqual(source.count(old), 1)
            source = source.replace(old, new)
        self.assertEqual(source, (HERE / "typed" / FILE).read_text())


class Recorded(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.first = json.loads((HERE / "first.json").read_text())
        cls.result = json.loads((HERE / "results.json").read_text())

    def test_first_attempt(self):
        rows = self.first["commands"]
        self.assertEqual(self.result["seal"], SEAL)
        self.assertIn(SEAL, (HERE / "README.md").read_text())
        self.assertEqual(self.result["samples"], len(sealed().vectors))
        self.assertEqual([row["status"] for row in rows], [0, 0, 0, 1])
        for row, key in zip(rows[:3], ("legacy", "typed", "ordinary"), strict=True):
            arm = self.result["arms"][key]
            self.assertEqual(row["binary"], self.result["builds"][ARMS[key][0]])
            self.assertEqual(row["source"], arm["source"])
            self.assertEqual(row["stdout"], arm["interpreter"])
            self.assertEqual(row["stderr"], "")
            self.assertEqual(json.loads(row["summary"][0]),
                             dict(engine="interpreter", status="ok", checked=1812, samples=1812))
        self.assertIn("18:18: E_SYNTAX", rows[-1]["stderr"])
        self.assertIn("22:26: E_RANGE", self.result["refusals"]["overflow"])
        self.assertIn("25:25: E_TYPE", self.result["refusals"]["untyped"])

    def test_paths(self):
        arms = self.result["arms"]
        self.assertEqual(arms.keys(), ARMS.keys())
        self.assertEqual(arms["legacy"]["outputs"], arms["ordinary"]["outputs"])
        self.assertEqual(arms["ordinary"]["orc"], arms["typed"]["orc"])
        self.assertEqual(len({a["interpreter"] for a in arms.values()}), 1)
        for name, arm in arms.items():
            self.assertEqual(arm["state_bits"], 26)
            self.assertEqual(arm["nodes"], 145 if name == "typed" else 156)
            self.assertEqual(set(arm["outputs"]), {"ir", "netmap", *FORMATS})
            self.assertEqual(set(arm["hardware"]), set(FORMATS))
            for data in arm["hardware"].values():
                self.assertEqual(data, dict(flops=26, combinational=144, depth=24))
            self.assertEqual(arm["faults"].keys(), MUTATIONS.keys())
            for fault, data in arm["faults"].items():
                self.assertEqual(data["first_difference"], list(difference(fault)))
                self.assertEqual(data["interpreter"], "detected")
                if name != "legacy":
                    self.assertEqual(data["orc"], "detected")
                self.assertEqual(data["hardware"], dict.fromkeys(FORMATS, "detected"))
