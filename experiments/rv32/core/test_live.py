import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..contract import BASE, INITIAL, expected
from .__main__ import fault_context, image
from .live import commit, observe
from .oracle import cases, retirement, vectors


class MonitorTests(unittest.TestCase):
    def test_r0_identity(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            self.assertEqual(image(work, None), INITIAL)
            wrong = work / "sum.elf"
            wrong.write_bytes(INITIAL)
            with self.assertRaisesRegex(ValueError, "wrong sum.elf"):
                image(work, wrong)

    def test_first_mismatch(self):
        before = retirement(expected()[0])
        changed = dict(before, rd_data=BASE + 1)
        record = json.dumps(dict(sample=6, before=changed, after=before))
        with self.assertRaisesRegex(ValueError, "sample 6 before rd_data"):
            observe(record, 6, before, before, "bad")
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            observe('{"sample":6,"sample":6}', 6, before, before, "bad")

    def test_fault_context(self):
        rows, _ = vectors(next(cases()), {})
        for sample, order, mnemonic in ((5, 0, "lui"), (96, 18, "sw")):
            context = fault_context(rows, sample)
            self.assertEqual(context["order"], order)
            self.assertEqual(context["assembly"].split()[0], mnemonic)
            self.assertEqual(context["memory"], expected()[order].memory)

    def test_commit_monitor(self):
        for case in cases():
            for c in case.commits:
                self.assertEqual(commit(c.order, retirement(c)), c)
