"""Check the alternative cache lifetime against the same independent evidence."""
import gzip
import json
import unittest

from ..stage86reuse.__main__ import verify as verify_windows
from . import continuous, check, HERE, PATCH


class Scoped(unittest.TestCase):
    def test_windows(self):
        report = verify_windows(HERE/"results", patch=PATCH)
        self.assertEqual(len(report["windows"]), 2)

    def test_repeated_failure_and_dense_graphs(self):
        data = json.loads(gzip.decompress((HERE/"checks.json.gz").read_bytes()))
        self.assertFalse(any(row["risk"] for row in check.verify(data).values()))
        data["edges"]["history"].pop()
        with self.assertRaisesRegex(ValueError, "changed edge"):
            check.verify(data)

    def test_changed_parameter(self):
        trial = json.loads((HERE/"build.json").read_bytes())["compiler"]
        data = json.loads(gzip.decompress((HERE/"continuous.json.gz").read_bytes()))
        risk = {k for k, v in continuous.verify(data, trial).items() if v["risk"]}
        self.assertEqual(risk, {f"parameter/{n}" for n in (128, 256, 512)})
        row = data["cases"]["parameter/256"]["replies"]
        row["leaf"] = row["restore"]
        with self.assertRaisesRegex(ValueError, "wrong specialization"):
            continuous.verify(data, trial)
