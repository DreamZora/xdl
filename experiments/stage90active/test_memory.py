"""Regression checks for the native traversal and its independent object probe."""
import unittest

from ..stage90reuse import digest
from . import CPUS, HERE, MEMORY, load, memory

ARCHIVE = HERE / "memory"


class Memory(unittest.TestCase):
    def setUp(self):
        self.rows = load(ARCHIVE, CPUS)

    def test_active(self):
        self.assertEqual([digest(ARCHIVE / f"{mode}.json") for mode in CPUS],
                         ["962c8413072b6c39ca7760889e5e0fbb1caeda4eb92dbd34b1c3c8ba10e3f341",
                          "c515dd79c9edf8f1955e1e1d18333615180f7bfc652d5a4b0ccf49973b2f3504"])
        result = memory(self.rows)
        self.assertEqual(result["plain"]["server"]["first_growth"], 20)
        self.assertEqual(result["plain"]["server"]["after_404"], -4)
        self.assertEqual(result["objects"]["visits"], [0] * 41)

    def test_old_flat_claimed_as_deployed(self):
        old = load(MEMORY / "rc2", ["flat"])["flat"]
        self.rows["objects"] = dict(old, mode="objects")
        with self.assertRaisesRegex(ValueError, "sources"):
            memory(self.rows)

    def test_closure_before_last_sample(self):
        self.rows["objects"]["log"][4]["visits"] = 1
        with self.assertRaisesRegex(ValueError, "closures"):
            memory(self.rows)

    def test_instrumented_server_claimed_as_plain(self):
        self.rows["plain"] = dict(self.rows["objects"], mode="plain", cpu=4)
        with self.assertRaisesRegex(ValueError, "instrumented"):
            memory(self.rows)
