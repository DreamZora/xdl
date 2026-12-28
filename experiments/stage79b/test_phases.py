"""A timing breakdown is usable only with matching artifacts and complete intervals."""
import gzip
import json
from unittest import TestCase

from . import HERE, check


class TestPhases(TestCase):
    def setUp(self):
        self.row = json.loads(gzip.decompress((HERE/"samples.json.gz").read_bytes()))

    def test_archive(self):
        report = check(self.row)
        for case in report.values():
            self.assertGreater(case["verify"]["stages"]["parse"][1],
                               case["verify"]["groups"]["render"][1])

    def test_bad_probe(self):
        process = self.row["runs"]["r6c"][2]["values"]["B"]["verify"]
        spans = process["spans"]
        spans[-1][1] = process["wall"]
        with self.assertRaisesRegex(ValueError, "invalid spans"):
            check(self.row)
        spans.pop()
        with self.assertRaisesRegex(ValueError, "sequence"):
            check(self.row)

    def test_wrong_input(self):
        self.row["cases"]["n4b"]["reply"] = "0"*64
        with self.assertRaisesRegex(ValueError, "identity"):
            check(self.row)

    def test_missing_controls(self):
        self.row["cases"]["r6c"]["controls"].pop("duplicate key")
        with self.assertRaisesRegex(ValueError, "controls"):
            check(self.row)

    def test_missing_comparison(self):
        self.row["runs"]["n4b"].pop()
        with self.assertRaisesRegex(ValueError, "triplets"):
            check(self.row)
