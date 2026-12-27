"""Keep the offline archive and the count of distinct commands reproducible."""
import json
import unittest

from .__main__ import ARCHIVE, commands, report


class Corpus(unittest.TestCase):
    def test_aggregate_and_receipts(self):
        results = report()
        self.assertEqual(results, json.loads(ARCHIVE.read_text()))
        self.assertEqual(len(set(commands())), results["full_copies"]["commands"])
        self.assertEqual(set(results["full_copies"]["final_masks"]), {"1", "3", "7", "15"})
        counts = results["all_lengths"]["bursts_by_bytes"]
        self.assertEqual(sum(int(size)*n for size, n in counts.items()), sum(range(1, 4097)))
        self.assertEqual(results["interruptions"], dict(read_error=4, write_error=22, reset=40))
