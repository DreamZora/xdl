from unittest import TestCase

from xumi_tools.replay.writes import compare_masked_writes


class MaskedWrites(TestCase):
    edges = [2, 8, 15, 19]

    def check(self, accepted, observed, **kwargs):
        options = dict(width=8, depth=3, latency=1, sampled_edges=self.edges)
        return compare_masked_writes(self.edges, accepted, observed, **(options | kwargs))

    def test_split_and_inactive_data(self):
        rows = [[2, 0, 255, 0], [8, 2, 255, 0xf0], [15, 1, 0x55, 0xff]]
        out = [[15, 2, 0x43, 0x40], [15, 2, 0xb0, 0xb0], [19, 1, 0x55, 255]]
        actual = self.check(rows, out)
        self.assertEqual(actual["status"], "matched")
        self.assertEqual([actual[k] for k in ("accepted", "zero_masks", "observed", "fragments",
                                               "enabled_bits", "observed_bits")], [3, 1, 2, 3, 12, 12])
        bad = self.check(rows, out[1:])["first"]
        self.assertEqual((bad["event"], bad["accepted_at"], bad["sequence"], bad["missing"]), (15, 8, 2, 64))
        self.assertEqual(self.check(rows, out + [out[-1]])["first"]["duplicate"], 255)

    def test_kind_and_order(self):
        request = [[2, 0, 3, 5]]
        for observed, kind in (([], "missing"), ([[8, 0, 0, 5]], "data"),
                               ([[8, 1, 1, 5]], "address"), ([[8, 0, 3, 7]], "mask"),
                               ([[8, 0, 1, 1], [8, 0, 1, 5]], "duplicate"),
                               ([[2, 0, 1, 5], [8, 0, 1, 5]], "unexpected")):
            result = self.check(request, observed)
            self.assertEqual(result["status"], "failed")
            self.assertEqual(result["first"]["kind"], kind)
        late = self.check(request, [[15, 0, 1, 5]])
        self.assertEqual(late["differences"], 2)
        self.assertEqual(late["first"]["event"], 8)
        self.assertEqual(self.check([[2, 1, 1, 0]], [[8, 1, 1, 1]])["first"]["extra"], 1)

    def test_no_unproven_coverage(self):
        for samples in ([], [2, 8], [2, 8, 15], [2, 8, 15, 19, 20], [2, 8, 15, 19.0], [2, 8, 8, 19]):
            with self.assertRaisesRegex(ValueError, "observation calendar"):
                self.check([], [], sampled_edges=samples)
        with self.assertRaisesRegex(ValueError, "missing observation edge"):
            self.check([[19, 0, 0, 1]], [])
        rows = [[2, 0, 0, 1]]
        for actual in (rows, [[2, 0, 1, 1]]):
            merged = self.check(rows, actual, merged=True, latency=0)
            self.assertEqual(merged["status"], "incomplete")
            self.assertEqual(merged["coverage"], [[2, 0, 1]])
            self.assertEqual(merged["sampled"], [2, 19])

    def test_invalid(self):
        for row in ([1, 1, 3, 1], [2, 3, 0, 0], [2, 1, 0x100, 1], [2, 1, 0, -1], [2, 1, 0, 0x100],
                    [2, 1, 0, False], [2, 0, 1], [2, 1, 1, None]):
            with self.assertRaises(ValueError):
                self.check([row], [])
            with self.assertRaises(ValueError):
                self.check([], [row])
        with self.assertRaises(ValueError):
            self.check([[2, 0, 1, 1]] * 2, [])
        with self.assertRaises(ValueError):
            self.check([], [[8, 0, 1, 1], [2, 0, 1, 1]])

    def test_wide_enable(self):
        rows = [[2, 0, 1 << 4096, (1 << 4096) | 1]]
        self.assertEqual(self.check(rows, rows, width=4097, latency=0)["enabled_bits"], 2)
