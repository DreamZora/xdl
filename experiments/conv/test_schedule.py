import unittest

from .audit import transfers
from .oracle import corpus


class Transactions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows, cls.sections = corpus()

    def test_interrupted_and_complete(self):
        self.assertEqual([c for _, _, _, c in self.sections],
                         ["computing", "blocked", None, None, None])
        self.assertEqual(len(self.rows), 6770)
        for case, start, end, cancel in self.sections:
            result = transfers(case, self.rows[start:end], cancel)
            if not cancel:
                self.assertEqual(result["writes"], 175)
                self.assertEqual(result["counts"]["same_slot"], 123)
                if case.name != "probe":
                    self.assertGreaterEqual(result["counts"]["last_wait"], 9)
                    self.assertEqual(result["counts"]["triple_overlap"], 50)

    def test_reject_false_address_late_done_overwrite_and_duplicate(self):
        case, i, j, _ = self.sections[2]
        rows = self.rows[i:j]
        def check(pin, which, change, error):
            changed = rows.copy()
            n = next(n for n, row in enumerate(rows[1:], 1)
                     if which(row["before"], row["inputs"]))
            before = rows[n]["before"]
            changed[n] = dict(rows[n], before=before | {pin: change(before[pin])})
            with self.assertRaisesRegex(ValueError, error):
                transfers(case, changed, None)

        check("rd_slot", lambda v, p: v["launch"], lambda x: 1-x, "unavailable tile|wrong bank")
        check("raw_done", lambda v, p: v["raw_done"], lambda _: 0, "done pulse")
        check("publish", lambda v, p: v["commit"] and not v["publish"],
              lambda _: 1, "incomplete sum")
        check("out_addr", lambda v, p: v["valid_out"] and v["out_addr"] == 1,
              lambda _: 0, "duplicate|under stall")
        check("out_addr", lambda v, p: v["valid_out"] and v["out_addr"] == 2,
              lambda _: 175, "out-of-bounds|under stall")

    def test_missing_tail(self):
        case, i, j, _ = self.sections[-1]
        with self.assertRaisesRegex(ValueError, "incomplete"):
            transfers(case, self.rows[i:j-4], None)
