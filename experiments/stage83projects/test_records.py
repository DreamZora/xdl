import gzip
import json
from unittest import TestCase

from ..stage83build.archive import audit
from . import HERE, ROOT, check, read


class Records(TestCase):
    def setUp(self):
        self.receipt = audit(ROOT/"stage83build/rc2")
        self.report = json.loads(gzip.decompress((HERE/"reports.json.gz").read_bytes()))

    def test_reports(self):
        self.assertEqual(check(self.report, self.receipt), read(HERE/"summary.json"))

    def test_reject_changed_diagnostic(self):
        self.report["edge"]["cases"]["syntax/duplicate_space"]["result"][2] += " "
        with self.assertRaisesRegex(ValueError, "baseline"):
            check(self.report, self.receipt)

    def test_reject_wrong_tool_or_clock_coverage(self):
        old = self.report["timing"]["t2"]["identity"]
        old["compiler"] = self.report["summary"]["orc"]
        with self.assertRaisesRegex(ValueError, "timing compiler"):
            check(self.report, self.receipt)
        old["compiler"] = self.report["summary"]["compiler"]
        self.report["clocks"]["excluded"].remove("hold")
        with self.assertRaisesRegex(ValueError, "clock coverage"):
            check(self.report, self.receipt)
