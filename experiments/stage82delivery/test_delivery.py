from copy import deepcopy
from pathlib import Path
from unittest import TestCase

from . import HERE, decide, interval, read, table
from .memory import summary


class Delivery(TestCase):
    def test_order_statistics(self):
        ratios = [i/100 for i in range(93, 105)]
        self.assertEqual(interval(ratios[::-1]), [.95, 1.02])
        with self.assertRaises(ValueError):
            interval(ratios[1:])

    def test_reject_missing_or_forged_memory(self):
        samples = read(HERE/"rss.json")
        self.assertEqual(set(summary(samples)), {"r6c", "n4b"})
        for field in ("binaries", "controls", "phase", "sample"):
            data = deepcopy(samples)
            if field == "binaries":
                data[field].reverse()
            elif field == "controls":
                del data["cases"]["r6c"]["controls"]["stale"]
            elif field == "phase":
                del data["rss_kib"]["n4b"][0]["values"]["A"]["verify"]
            else:
                data["rss_kib"]["r6c"].pop()
            with self.subTest(field=field), self.assertRaises(ValueError):
                summary(data)

    def test_reject_wrong_input_and_program(self):
        original = read(HERE.parent/"stage79a/1.json.gz")
        for field in ("binaries", "cases"):
            data = deepcopy(original)
            data[field].clear()
            with self.subTest(field=field), self.assertRaises(ValueError):
                table(data)

    def test_no_splicing_or_continuation(self):
        # The historical 79d pair has one eligible window and one interference.
        folder = Path(__file__).resolve().parents[1]/"stage79d/output"
        good, bad = (read(folder/f"{i}.json.gz") for i in (1, 2))
        early = deepcopy(good)
        early["samples"] = early["samples"][:11]
        with self.assertRaisesRegex(ValueError, "truncated load survey"):
            table(early)
        pairs = [[good, bad], [bad, good]]
        with self.assertRaisesRegex(ValueError, "duplicate"):
            decide([[good, good]])
        groups = [deepcopy(pair) for pair in pairs*2]
        for i, group in enumerate(groups):
            for entry in group:
                entry["preflight"]["windows"][0]["seconds"] += i
        self.assertFalse(decide(groups)["results"])
        with self.assertRaises(ValueError):
            decide(pairs)
        with self.assertRaises(ValueError):
            other = deepcopy(good)
            other["preflight"]["windows"][0]["seconds"] += 10
            decide([[good, other], *pairs])
        with self.assertRaises(ValueError):
            decide([[bad]])
