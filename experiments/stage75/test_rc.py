"""The RC workspace report must differ from preview only by declared programs."""

from copy import deepcopy
import json
from unittest import TestCase

from . import HERE, receipt


class Candidate(TestCase):
    def test_report(self):
        row = json.loads((HERE / "rc.json").read_bytes())
        receipt.validate(row)
        self.assertEqual(row["commit"], "ef9672ee2ea4bc830055faf1f48d13fc9f275b70bc3a4a0076bc79f4e9865007")
        self.assertEqual(row["package"], "f6b23ced0a4b92ebcce795ae4a98530486a2e3d0b1d59f021c083339f1322b42")
        for key in ("report", "preview", "version", "libraries"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                receipt.validate(dict(row, **{key: "0"*64}))
        for key in ("baseline", "compiler", "orc"):
            bad = deepcopy(row)
            bad["programs"][key] = "0"*64
            with self.subTest(key=key), self.assertRaises(ValueError):
                receipt.validate(bad)
        with self.assertRaises(ValueError):
            receipt.validate(dict(row, example=dict(row["example"], checked=0)))
