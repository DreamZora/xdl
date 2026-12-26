import unittest

from .engine_paths import FIELDS, MODES, order, read_case, schedule, valid_rounds


class EnginePaths(unittest.TestCase):
    def test_stimuli_alternate_and_modes_are_balanced(self):
        sizes = (2, 64, 1024, 2048, 4096, 8192)
        runs = list(schedule(sizes, 12, 102))
        self.assertTrue(all(a[0] != b[0] for a, b in zip(runs, runs[1:])))
        for index, n in enumerate(sizes):
            orders = [order(3, index, r) for size, r in runs if r and size == n]
            self.assertEqual(len(orders), 102 if index == 0 else 12)
            self.assertEqual(len(set(orders)), 6)
            for mode in MODES:
                for i in range(3):
                    self.assertEqual(sum(o[i] == mode for o in orders), len(orders)//3)
        self.assertTrue(valid_rounds(12, 102))
        for args in [(11, 102), (12, 100), (12, 6), (0, 102), (12, 12.0)]:
            self.assertFalse(valid_rounds(*args))

    def test_reject_reordered_stale_and_partial_rows(self):
        hashes = {2: "a", 64: "b"}
        data = []
        prev = None
        for n, r in schedule(tuple(hashes), 2, 3):
            if r:
                for mode in order(0, list(hashes).index(n), r):
                    row = ("alu", str(n), str(r), mode, hashes[n], str(prev), "9", "5", "6")
                    data.append(dict(zip(FIELDS, row, strict=True)))
            prev = n

        def parse(rows):
            return read_case(iter(rows), 0, "alu", hashes, 2, 3)

        self.assertEqual(len(parse(data)["alu", 2]["orc"]), 3)
        for bad in (data[::-1], data[:-1], [data[0], *data],
                    *([data[0] | {k: v}, *data[1:]] for k, v in
                      (("cli_ns", "-1"), ("session_ns", "0"), ("peak_kib", ""),
                       ("previous_samples", "2"), ("vector_sha256", "stale")))):
            with self.assertRaises(ValueError):
                parse(bad)
