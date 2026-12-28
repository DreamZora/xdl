"""Check archived layouts, active paths, cold initialization and injected errors."""
from copy import deepcopy
import json
from pathlib import Path
import unittest

from ..stage57sta.reference import CORNERS, digest
from . import BASE, DESIGN, HERE, LAYOUTS, PKG, PREVIOUS, constants, logical, word
from .__main__ import ARCHIVE, CASES


class TestLayouts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads(ARCHIVE.read_bytes())
        cls.layouts = cls.data["layouts"]
        cls.original = json.loads((HERE.parent/"stage64sta/results.json").read_bytes())["cases"]

    def test_provenance(self):
        for source in self.data["sources"]["files"]:
            self.assertEqual(source["sha256"], digest(Path(source["path"])))
        self.assertEqual(self.data["budget"], digest(DESIGN[-1]))
        for package, key in ((PREVIOUS, "legacy"), (PKG, "current")):
            self.assertEqual(self.data["locks"][package.name+".lock"],
                             digest(HERE.parent/"stage69"/f"{key}.lock"))

    def test_cold_and_active_words(self):
        for n, states in ((1, [8, 10, 12, 14]), (2, [4, 12, 20, 28])):
            sim = self.layouts[str(n)]["simulation"]
            self.assertEqual(sim["events"], 13052)
            self.assertEqual(sim["cold"], word(n, None))
            self.assertEqual(sim["cold"]["known"], 8 if n == 1 else 5)
            self.assertEqual(sim["first_reset"], dict(known=2**(n+3)-1, value=states[0]))
            self.assertEqual([word(n, c)["value"] for c in range(4)], states)

    def test_endpoint_identity(self):
        for n, slots in LAYOUTS.items():
            trial = self.layouts[str(n)]
            resources = deepcopy(trial["resources"])
            self.assertEqual(len(logical(n, resources)), 77)
            self.assertEqual(trial["previous"], "E_PORT: queued")
            meta = trial["inventory"]
            self.assertEqual(meta["counts"], dict(timed=14, constant=n+1, unused=n+1, missing=0))
            self.assertEqual({k: (v["value"], v["valid_from"]) for k, v in meta["ports"].items()
                              if v["status"] == "constant"}, constants(n))
            marker = meta["removed_registers"]["BufferedMeter.marker[0]"]
            self.assertEqual((marker["initial"], marker["valid_from"]), ("unknown", "after_reset"))
            for a, b in resources["pairs"]:
                if b == f"queued[{slots.index('q1')}]":
                    resources["pairs"].remove([a, b])
                    break
            with self.assertRaisesRegex(ValueError, "missing pairs"):
                logical(n, resources)

    def test_views_and_rejections(self):
        for trial in self.layouts.values():
            self.assertEqual(set(trial["faults"]), {"wrong_tie", "unknown", "grounded_data", "undriven",
                            "missing_bit", "reset_value", "next", "swapped_data"})
            for key in CASES:
                case = trial["cases"][key]
                self.assertEqual(case["relation"], digest(BASE/f"{key}.toml"))
                self.assertEqual(case["stale"], "E_STALE")
                waived = 4 if key == "reviewed" else 0
                self.assertEqual(len(case["cuts"]["lost"]), 2)
                self.assertEqual(len(case["cuts"]["found"]), 2 if waived else 0)
                for corner in CORNERS:
                    current, ctrl = case["views"][corner], self.original[key]["views"][corner]
                    self.assertEqual(current["normalized"], ctrl["points_sha256"])
                    self.assertEqual((current["observed"], current["waived"]), (154-waived, waived))
                    self.assertTrue(current["substituted_warning"].startswith("E_COVERAGE"))
                    cut = case["cuts"]["views"][corner]
                    self.assertEqual(cut["observed"], 150 if waived else 152)
                    self.assertTrue(cut["rejected"].startswith("E_COVERAGE"))
