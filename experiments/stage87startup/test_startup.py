from collections import Counter
import unittest

from ..stage83legacy import read
from . import CPUS, HERE, MODES, ROUNDS
from .__main__ import schedule, verify


class Startup(unittest.TestCase):
    def setUp(self):
        self.data = read(HERE / "samples.json.gz")

    def test_balance_and_limits(self):
        for cpu in CPUS:
            order = list(schedule(cpu))
            for mode in MODES:
                labels = [k for _, m, k in order if m == mode]
                counts = Counter(zip(*[iter(labels)] * 3, strict=True))
                self.assertEqual(len(counts), 6)
                self.assertEqual(set(counts.values()), {ROUNDS // 6})
        results = verify(self.data)
        self.assertEqual(len(results), 4)
        self.assertTrue(all(not fields[k]["risk"] for fields in results.values() for k in ("wall", "total")))

    def test_changed_response(self):
        self.data["windows"][1]["records"][-1]["response"] = ""
        with self.assertRaisesRegex(ValueError, "reply"):
            verify(self.data)

    def test_swapped_mode(self):
        records = self.data["windows"][0]["records"]
        records[0], records[3] = records[3], records[0]
        with self.assertRaisesRegex(ValueError, "request"):
            verify(self.data)

    def test_no_exclusion_of_startup(self):
        row = self.data["windows"][0]["records"][4]
        row["total"] = row["wall"]
        with self.assertRaisesRegex(ValueError, "clock"):
            verify(self.data)
