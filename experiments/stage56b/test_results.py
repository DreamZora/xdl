"""Verify identities, balanced ordering and recomputed statistics without a timing gate."""
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..stage54perf.__main__ import ROUNDS, summarize
from ..stage56a.__main__ import LAYOUT, prepare
from .__main__ import GROUPS, schedule

HERE = Path(__file__).resolve().parent


class Versions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.trials = [json.loads((HERE / f"{name}.json").read_bytes()) for name in ("main", "recheck")]

    def test_input_and_output_identity(self):
        with TemporaryDirectory() as tmp:
            _, inputs = prepare(Path(tmp))
        baseline = json.loads((HERE.parent / "stage55install/main.json").read_bytes())
        self.assertEqual(self.trials[0]["compilers"], self.trials[1]["compilers"])
        for report in self.trials:
            self.assertEqual(report["layout"], LAYOUT)
            self.assertEqual(report["inputs"], inputs)
            self.assertEqual(report["sv"], baseline["proof"]["package"]["sv"])
            old, new = (report["compilers"][name] for name in ("old", "new"))
            self.assertEqual(old, baseline["compilers"]["new"])
            self.assertNotEqual(old["sha256"], new["sha256"])
            self.assertRegex(new["sha256"], r"^[0-9a-f]{64}$")
            self.assertGreater(new["size"], 0)

    def test_pairing_and_statistics(self):
        self.assertEqual(ROUNDS, 12)
        self.assertEqual(GROUPS, dict(native_short=("short", True), native_wide=("wide", True),
                                      native_deep=("deep", True), exact_deep=("deep", False)))
        width = len(GROUPS)
        for report in self.trials:
            rows = report["rows"]
            self.assertEqual(len(rows), ROUNDS * width)
            slots = Counter()
            for i in range(ROUNDS):
                block = rows[i * width:(i + 1) * width]
                self.assertEqual([r["group"] for r in block], schedule(i)[0])
                self.assertCountEqual([r["group"] for r in block], GROUPS.keys())
                for slot, row in enumerate(block):
                    self.assertEqual(row["round"], i)
                    self.assertEqual(row["order"], ("ab", "ba")[i % 2])
                    slots[row["group"], slot, row["order"]] += 1
                    for side in "ab":
                        self.assertEqual(set(row[side]), {"warm_sv"})
                        self.assertIs(type(row[side]["warm_sv"]), int)
                        self.assertGreater(row[side]["warm_sv"], 0)
            for group in GROUPS:
                for slot in range(width):
                    self.assertCountEqual([slots[group, slot, order] for order in ("ab", "ba")], [1, 2])
            self.assertEqual(report["summary"], summarize(rows))

    def test_probes_and_reads(self):
        before = json.loads((HERE.parent / "stage55install/audit.json").read_bytes())
        audit = json.loads((HERE / "audit.json").read_bytes())
        self.assertEqual(audit["compiler"], self.trials[0]["compilers"]["new"]["sha256"])
        self.assertEqual(audit["sv"], before["sv"])
        for layout, links in (("short", 13), ("deep", 29)):
            after = audit["counts"][layout]
            old = before["counts"][layout]
            self.assertEqual(after["exact"], old["exact"])
            self.assertEqual(after["native"], dict(old["native"], openat2=10, readlink=links))
