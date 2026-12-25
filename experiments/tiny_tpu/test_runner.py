from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from .__main__ import compare, validate_xml
from .oracle import trace


class RunnerTest(unittest.TestCase):
    def test_unknown_or_incomplete(self):
        samples = [next(trace())]
        rows = [f"0 {phase} 0 {'0' * 128}" for phase in ("reset", "edge")]
        self.assertIsNone(compare(samples, rows))
        for invalid in (rows[:1], rows[::-1], rows + rows[:1],
                        [rows[0], rows[1][:-1] + "x"],
                        [rows[0], rows[1].replace("edge 0", "edge z")]):
            with self.assertRaises(ValueError):
                compare(samples, invalid)

    def test_actual_suite_must_match(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "pe.xml"
            for change in ("", "<failure/>", "<skipped/>", "<error/>", "missing", "duplicate"):
                second = f'<testcase name="pe_random">{change}</testcase>'
                if change == "missing":
                    second = ""
                if change == "duplicate":
                    second *= 2
                path.write_text(f'<testsuite><testcase name="pe_basic"/>{second}</testsuite>')
                if change:
                    with self.assertRaises(ValueError):
                        validate_xml(path, "pe")
                else:
                    self.assertEqual(validate_xml(path, "pe"), ["pe_basic", "pe_random"])
