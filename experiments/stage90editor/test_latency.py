"""Check the archived Capture edit order and the published quantiles."""
from hashlib import sha256
import json
from pathlib import Path
import unittest

from .latency import summary

HERE = Path(__file__).resolve().parent


class Latency(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((HERE / "baseline.json").read_bytes())

    def test_baseline(self):
        archive = HERE.parent / "stage83build/rc2/results.json"
        compiler = json.loads(archive.read_bytes())["builds"][0]["programs"]["static"]
        self.assertEqual(self.data["program"], compiler)
        # Pin the historical input and result without requiring a Git checkout.
        self.assertEqual(self.data["editor"],
                         "8a2ba914741864f925dd122e7120d517b8beeb1af405571081e56f8f15abc0b0")
        self.assertEqual(sha256((HERE / "baseline.json").read_bytes()).hexdigest(),
                         "fc868db0817798aebd1cb73283bbb93b29dab7c9f941620bac0056f21dd1c186")
        self.assertEqual(len(self.data["samples_ns"]), 404)
        self.assertEqual(summary(self.data), self.data["p50_p95_ns"])

    def test_incomplete_recovery(self):
        self.data["samples_ns"].pop()
        with self.assertRaises(ValueError):
            summary(self.data)

    def test_out_of_order(self):
        rows = self.data["samples_ns"]
        rows[0], rows[1] = rows[1], rows[0]
        with self.assertRaises(ValueError):
            summary(self.data)
