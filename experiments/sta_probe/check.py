"""Reproduce five OpenSTA 2.0.17 reports, including the misleading ones."""

import os
from pathlib import Path
import subprocess
import unittest


class TimingCoverage(unittest.TestCase):
    def test_output_paths(self):
        # case, matched ports, fast.max, slow.min, slow.max, worst, warning count
        cases = [
            ("pass",    2, "3.00", "4.00",  "1.00",  "1.00", 0),
            ("fail",    2, "1.00", "4.00", "-1.00", "-1.00", 0),
            ("missing", 1, "1.00", "none",  "none",  "1.00", 2),
            ("typo",    1, "1.00", "none",  "none",  "1.00", 3),
            ("cut",     2, "1.00", "none",  "none",  "1.00", 0),
        ]
        for case, count, fast, early, late, worst, warnings in cases:
            with self.subTest(case=case):
                run = subprocess.run(
                    ["sta", "-no_init", "-no_splash", "-exit", "demo.tcl"],
                    cwd=Path(__file__).resolve().parent,
                    env={**os.environ, "CASE": case},
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, timeout=10,
                )
                log = run.stdout
                self.assertEqual(run.returncode, 0, log)
                self.assertNotIn("Error:", log)
                self.assertEqual(log.count("Warning:"), warnings, log)
                if case in ("missing", "typo"):
                    self.assertIn("unconstrained endpoint", log)
                if case == "typo":
                    self.assertIn("port 'slwo' not found", log)
                self.assertIn(f"worst slack {worst}", log.splitlines())
                summary = (
                    f"matched {count} fast.min 2.00 fast.max {fast} "
                    f"slow.min {early} slow.max {late}"
                )
                self.assertEqual(log.splitlines()[-1:], [summary], log)
                print(case, summary)


if __name__ == "__main__":
    unittest.main()
