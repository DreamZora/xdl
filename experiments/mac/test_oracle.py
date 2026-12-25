import unittest

from .oracle import chain, products


class MacOracle(unittest.TestCase):
    def test_all_pairs(self):
        rows = {(p["a"], p["b"]): y["product"] for p, _, y in products()}
        self.assertEqual(len(rows), 65536)
        self.assertEqual(rows[128, 128], 16384)
        self.assertEqual(rows[127, 128], (-16256) & 0xffff)
        self.assertEqual(rows[255, 1], 65535)

    def test_reset_hold_transfer_wrap(self):
        rows = list(chain())
        self.assertEqual(len(rows), 4096)
        self.assertIsNone(rows[0][1])
        for a, b in zip(rows, rows[1:]):
            self.assertEqual(b[1], a[2])
        s = [r[2] for r in rows]
        self.assertEqual(s[1], dict(weight0=255, weight1=2, act0=3, act1=0, sum0=7, sum1=0))
        self.assertEqual(s[2], dict(weight0=255, weight1=2, act0=4, act1=3, sum0=0xfffffffc, sum1=13))
        self.assertEqual(s[3]["sum0"], 0x8000007e)
        self.assertEqual(s[3]["sum1"], 4)
        self.assertEqual(s[4]["sum0"], 16383)
        self.assertEqual(s[5]["sum0"], 0x7fffff80)
        self.assertEqual(s[5]["sum1"], 32767)
        self.assertEqual(set(s[6].values()), {0})
