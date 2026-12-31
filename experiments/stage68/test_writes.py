from unittest import TestCase

from xumi_tools.replay.writes import compare_writes


class Writes(TestCase):
    def verify(self, accepted, observed, edges=(1, 3, 99), delay=1):
        return compare_writes(edges, accepted, observed, latency=delay, depth=3, width=8)

    def test_edge_count_and_back_to_back(self):
        rows = [[1, 0, 0], [3, 2, 255]]
        self.assertEqual(self.verify(rows, [[3, 0, 0], [99, 2, 255]])["status"], "matched")
        self.assertEqual(self.verify(rows, rows, delay=0)["status"], "matched")
        self.assertEqual(self.verify([[1, 2, 5]], [[99, 2, 5]], delay=2)["status"], "matched")
        self.assertEqual(self.verify([], [])["status"], "matched")

    def test_missing_unexpected_and_wrong_word(self):
        rows = [[1, 0, 0]]
        for observed, kind in (([], "missing"), ([[3, 0, 1]], "mismatch"), ([[3, 2, 0]], "mismatch"),
                               ([[3, 0, 0], [99, 0, 0]], "unexpected")):
            result = self.verify(rows, observed)
            self.assertEqual(result["differences"], 1)
            self.assertEqual(result["first"]["kind"], kind)
        late = self.verify(rows, [[99, 0, 0]])
        self.assertEqual(late["differences"], 2)
        self.assertEqual(late["first"]["event"], 3)
        self.assertEqual(late["first"]["accepted_at"], 1)

    def test_truncated_and_bad_edges(self):
        with self.assertRaisesRegex(ValueError, "missing observation"):
            self.verify([[99, 0, 5]], [])
        for edges in ([], [1, True], [2, 1], [1, 1], [0, 1]):
            with self.assertRaisesRegex(ValueError, "calendar"):
                self.verify([], [], edges)
        for delay in (True, -1, 2.5):
            with self.assertRaisesRegex(ValueError, "latency"):
                self.verify([], [], delay=delay)

    def test_invalid_rows(self):
        for rows in ([[1, 0, 3], [1, 1, 4]], [[3, 0, 0], [1, 0, 0]], [[2, 0, 0]],
                     [[1, -1, 4]], [[1, 3, 4]], [[1, 1, -1]], [[1, 0, 256]], [[1, 1, False]], [[1, 1]]):
            with self.assertRaises(ValueError):
                self.verify([], rows)
            with self.assertRaises(ValueError):
                self.verify(rows, [])
