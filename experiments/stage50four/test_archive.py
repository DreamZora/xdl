"""Recompute the interpretation contract independently of hardware tools."""
import json
import unittest

from ..stage7d.measure import digest
from . import behavioral, consensus, fingerprint, pairs
from .__main__ import FORMATS, HERE, SOURCES, observation


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.evidence = json.loads((HERE/"results.json").read_bytes())
        cls.cases = cls.evidence["cases"]

    def test_complete_inputs_and_interpreter(self):
        self.assertEqual(self.evidence["sources"], {p.name: digest(p) for p in SOURCES})
        self.assertEqual(set(self.cases), {"3x3", "3x5"})
        for key, report in self.cases.items():
            a, b = map(int, key.split("x"))
            rows = list(pairs(a, b))
            exact = [consensus(*pair) for pair in rows]
            raw = [behavioral(pair, word) for pair, word in zip(rows, exact, strict=True)]
            self.assertEqual(report["rows"], 3**(a+b))
            self.assertEqual(report["inputs"], fingerprint(rows))
            self.assertEqual(report["consensus"], observation(rows, exact, exact))
            self.assertEqual(report["interpreter"], observation(rows, exact, raw))

    def test_raw_mapped_and_extra_unknowns(self):
        for key, report in self.cases.items():
            hw = report["hardware"]
            self.assertEqual(set(hw), set(FORMATS))
            for target in FORMATS:
                raw = hw[target]["raw"]
                mapped = hw[target]["mapped"]
                self.assertEqual(mapped["cells"].get("$mul", 0), 0)
                if target == "gates":
                    self.assertNotIn("$mul", raw["cells"])
                    self.assertEqual(raw["outputs"], mapped["outputs"])
                else:
                    self.assertEqual(raw["cells"]["$mul"], 2)
                    self.assertEqual(raw["outputs"], report["interpreter"]["outputs"])
                    self.assertEqual(mapped["outputs"], hw["rtlil"]["mapped"]["outputs"])
                for pin in ("signed", "unsigned"):
                    ideal = report["consensus"][pin]["unknown_bits"]
                    for stage in (raw, mapped):
                        stats = stage[pin]
                        self.assertEqual(stats["unknown_bits"], ideal + stats["extra_x_bits"])
                        self.assertGreaterEqual(stats["extra_x_bits"], stats["extra_x_rows"])
                        self.assertGreater(stats["extra_x_rows"], 0)
                        first = stats["first_extra"]
                        self.assertEqual(first["exact"], consensus(first["a"], first["b"])[pin == "signed"])
                        self.assertGreater(first["got"].count("x"), first["exact"].count("x"))
                    self.assertGreater(mapped[pin]["behavior_differences"], 0, key)

    def test_zero_times_unknown(self):
        hw = self.cases["3x5"]["hardware"]
        for target in ("sv", "v", "rtlil"):
            self.assertEqual(hw[target]["raw"]["x_times_zero"], ["xxxxxxxx"]*2)
            self.assertEqual(hw[target]["mapped"]["x_times_zero"], ["00000000", "xxxxxx00"])
        for stage in ("raw", "mapped"):
            self.assertEqual(hw["gates"][stage]["x_times_zero"], ["00000000"]*2)
