import gzip
import json
from unittest import TestCase

from .report import HERE, review


class Review(TestCase):
    def setUp(self):
        self.data = json.loads(gzip.decompress((HERE/"samples.json.gz").read_bytes()))

    def test_decline(self):
        result = review(self.data)
        self.assertIn(["n4b", "duplicate"], result["stop"])
        self.assertIn(["r6c", "canonical"], result["stop"])
        self.assertTrue(result["cases"]["n4b"]["duplicate"]["tail_risk"])

    def test_remove_error(self):
        self.data["runs"]["n4b"].pop("duplicate")
        with self.assertRaisesRegex(ValueError, "modes"):
            review(self.data)

    def test_remove_repeat(self):
        self.data["runs"]["r6c"]["canonical"]["runs"][1]["values"].pop("R")
        with self.assertRaisesRegex(ValueError, "samples"):
            review(self.data)
