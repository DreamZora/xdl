import unittest

from .oracle import BANK_EDGES, DIGEST, bank_samples, fingerprint, pairs


class TestReference(unittest.TestCase):
    def test_inventory(self):
        self.assertEqual(fingerprint(), DIGEST)
        cases = list(pairs())
        self.assertEqual(sum(len(p.case.vectors) for p in cases[:4]), 2120)
        self.assertEqual(sum(len(p.case.vectors) for p in cases[4:]), 1060)
        self.assertEqual(cases[0].case, cases[3].case)

    def test_pair_wraparound_edits_and_sync_reset(self):
        expected = [(14, 6), (94, 262), (188, 524), (14, 6), (175, 262), (350, 262)]
        for snapshot, (a, b) in zip(pairs(), expected, strict=True):
            inputs, after, old = snapshot.case.vectors[526]
            self.assertEqual(inputs["rst"], 1)
            self.assertEqual(old, dict(a=a, b=b))
            self.assertEqual(after, dict(a=0, b=0))

    def test_bank_isolation_and_wraparound(self):
        observed = {}
        for row in bank_samples():
            if row["sample"] in (1, 6, 70, 591, 592, 66129, 66130):
                observed[row["sample"]] = row
        self.assertEqual(row["sample"], BANK_EDGES)
        self.assertIsNone(observed[1]["before"])
        self.assertEqual(sum(observed[6]["after"].values()), 5)
        self.assertEqual(observed[6]["after"]["q16"], 5)
        self.assertEqual(sum(observed[70]["after"].values()), 69)
        self.assertEqual(observed[591]["after"]["q16"], 10)
        self.assertEqual(observed[592]["before"]["q17"], 261)
        self.assertEqual(sum(observed[592]["after"].values()), 0)
        self.assertEqual(observed[66129]["before"]["q17"], 65535)
        self.assertEqual(sum(observed[66129]["after"].values()), 0)
        self.assertEqual(observed[66130]["after"]["q17"], 1)
        self.assertEqual(sum(row["after"].values()), 0)
