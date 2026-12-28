import json
from unittest import TestCase

from . import CASES, HERE, LATENCY, reference


class Comparison(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((HERE/"results.json").read_text())
        cls.runs = cls.data["configurations"]
        cls.books = {k: json.loads((HERE.parent/("stage68"+k)/"results.json").read_text())
                     for k in LATENCY}

    def test_common_acceptance(self):
        ref = reference()
        self.assertEqual(ref["input_sha256"], self.data["input_sha256"])
        self.assertEqual(ref["resets"], self.data["reset_edges"])
        self.assertEqual(ref["counts"], self.data["counts"])
        self.assertEqual(ref["accepted"][4], [390, 255, 23163])
        self.assertEqual(self.data["forbidden"], [[338, 255, 3117]])
        for k, latency in LATENCY.items():
            self.assertEqual(self.books[k]["input_sha256"], ref["input_sha256"])
            self.assertEqual(self.runs[k]["ledger"], self.books[k]["ledger"])
            normal = self.runs[k]["runs"]["normal"]
            self.assertEqual(normal["latency"], latency)
            self.assertEqual(normal["at_reset"], [[398, 255, 23163]] if latency else [])
            self.assertEqual(normal["observed"], 405)
            self.assertEqual(normal["status"], "matched")
            wrong = self.runs[k]["wrong_latency"]
            self.assertEqual(wrong["differences"], 810)
            self.assertEqual(wrong["first"]["event"], 78)

    def test_actual_observations(self):
        for k in LATENCY:
            archive = self.books[k]["runs"]
            self.assertEqual(archive["normal"]["outputs_sha256"], archive["repeat"]["outputs_sha256"])
            self.assertEqual(len({r["sweep_sha256"] for r in archive.values()}), 1)
            for case in CASES:
                check = self.runs[k]["runs"][case]
                self.assertEqual(check["observed"], archive[case]["write_count"])
                self.assertEqual(check["first_output"], archive[case]["first_output"])
                self.assertEqual(archive[case]["outputs_sha256"], self.books["hard"]["runs"][case]["outputs_sha256"])
                self.assertEqual(check["first"] is None, case == "normal")

    def test_first_divergence(self):
        for k, expected in (("soft", [390, 398, 338]), ("hard", [398, 86, 346])):
            runs = self.runs[k]["runs"]
            self.assertEqual([runs[case]["first"]["event"] for case in CASES[1:]], expected)
            self.assertEqual([runs[case]["first_output"] for case in CASES[1:]], [402, None, 390])
            self.assertEqual(runs["repeat"]["differences"], 1 if k == "soft" else 405)
