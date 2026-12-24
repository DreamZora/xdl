"""Check the independent stream oracle even on hosts without LLVM or Icarus."""

import json
import unittest

from .measure import cases, compare, completion, stream


class ReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = {case.top: case for case in cases()}

    def test_inventory_and_stream_lengths(self):
        self.assertEqual({top: len(c.vectors) for top, c in self.cases.items()},
                         dict(Counter=96, Adder=50, Fifo2=192))
        for case in self.cases.values():
            lengths = (2, len(case.vectors) * 3)
            data, expected = stream(case, 3)
            for kind in ("jsonl", "bits"):
                self.assertEqual(tuple(len(v.splitlines()) for v in data[kind]), lengths)
            self.assertEqual(len(expected), sum(lengths))
            self.assertIsNone(json.loads(expected[0])["before"])
            self.assertEqual(json.loads(expected[-1])["after"], case.vectors[-1][1])
            if case.top == "Adder":
                self.assertTrue(all(json.loads(line)["before"] is None for line in expected))
                self.assertEqual(json.loads(expected[-1])["after"]["sum_out"], 2**65 - 1)

    def test_before_at_repeat_boundary(self):
        for top, before in (("Counter", dict(value=6)),
                            ("Fifo2", dict(ready_in=0, valid_out=1, data_out=168))):
            case = self.cases[top]
            _, expected = stream(case, 2)
            boundary = json.loads(expected[2 + len(case.vectors)])
            self.assertEqual(boundary["before"], before)
            self.assertEqual(boundary["after"], case.vectors[0][1])

    def test_stale_results_rejected_after_edit(self):
        for case in self.cases.values():
            old, expected = stream(case, 0)
            new, changed = stream(case, 0, change=True)
            self.assertEqual(old, new)
            with self.assertRaisesRegex(ValueError, "sample 1:"):
                compare(b"".join(expected), changed, 1)

    def test_late_mismatch_and_missing_or_wrong_completion(self):
        _, expected = stream(self.cases["Fifo2"], 2)
        rest = expected[2:] + [completion("orc", len(expected))]
        good = b"".join(rest)
        compare(good, rest, 3)
        for bad, index in ((b"".join(rest[:-1]), 387),
                           (good.replace(b'"orc"', b'"rtl"'), 387),
                           (good.replace(b'"sample":386', b'"sample":385'), 386)):
            with self.assertRaisesRegex(ValueError, f"sample {index}:"):
                compare(bad, rest, 3)


if __name__ == "__main__":
    unittest.main()
