"""Cross-check both owners against the independent pre-migration records."""
from collections import Counter
from pathlib import Path
import unittest

from xumi_tools.extensions import resolve
from .__main__ import CORNERS, HERE, PKG, fingerprint, read


class Migration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archive = read(HERE, "results.json")

    def test_package_and_scenarios(self):
        lock = resolve([PKG.resolve()], base=Path.cwd()).lock()
        self.assertEqual(self.archive["package"], fingerprint(lock))
        cases = self.archive["cases"]
        self.assertEqual(len(cases), 6)
        self.assertEqual({(case["top"], case["scenario"]) for case in cases},
                         {(top, name) for top in ("EventMeter", "BufferedMeter")
                          for name in ("related", "reviewed", "late")})

    def test_measured_paths_and_loads(self):
        for case in self.archive["cases"]:
            buffered = case["top"] == "BufferedMeter"
            baseline = read(HERE.parent/("stage64sta" if buffered else "stage61"), "results.json")
            tx = 8 if buffered else 6
            pairs = 77 if buffered else 62
            self.assertEqual(case["loads"], dict(tx_rst=tx, rx_rst=6))
            self.assertEqual(case["pairs"], pairs)
            self.assertEqual(case["mapped"], baseline["artifacts"]["mapped.v"] if buffered
                             else baseline["cases"]["related"]["mapped"])
            status = Counter(case["status"])
            self.assertEqual(status.total(), 6*pairs)
            name = case["scenario"]
            self.assertEqual(status["waived"], 12 if name == "reviewed" else 0)
            self.assertEqual(status["VIOLATED"], 3*tx if name == "late" else 0)
            self.assertEqual(status.keys() - {"waived", "VIOLATED"}, {"MET"})
            if name != "late" or buffered:
                original = baseline["cases"]["reset" if name == "late" else name]
                self.assertEqual(case["sdc"], original["sdc"])
                self.assertEqual(case["points"], {corner: original["views"][corner]["points_sha256"]
                                                  for corner in CORNERS})

    def test_rejections(self):
        for case in self.archive["cases"]:
            expected = (dict(missing="E_BUDGET", overlap="E_BUDGET", reset="E_BUDGET",
                             register_bits="E_RESET", clocked_memories="E_RESET", active_high="E_RESET")
                        if case["scenario"] == "related" else {})
            self.assertEqual(case["rejected"], expected)
