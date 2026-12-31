"""Check the proof inventory and score an independently edited module."""

from itertools import product
import json
import os
from pathlib import Path
import subprocess
import unittest

from .__main__ import POINTS, REPORT, ROOT, VERIFIED


class WidthTests(unittest.TestCase):
    def test_proofs(self):
        results = json.loads(REPORT.read_text())
        self.assertEqual(len(set(POINTS)), 102)
        self.assertEqual(results["proved"], [[w, n, (w, n) not in VERIFIED] for w, n in POINTS])
        self.assertTrue(all((w, n) in POINTS for w, n in product(range(1, 14), repeat=2) if w >= n))
        self.assertIn((26, 8), POINTS)
        self.assertIn((27, 8), POINTS)
        self.assertEqual(results["wrong_output_detected_at"], 4096)
        self.assertEqual(results["rejected"], [[0, 1, "E_PARAM"], [8, 0, "E_PARAM"],
                                               [7, 8, "E_CONSTRAINT"]])

    def test_independent_edit(self):
        compiler = Path(os.environ.get("XUMI_COMPILER", ROOT / "target/release/xumi"))
        if not compiler.is_file():
            self.skipTest("build the current Xumi binary to evaluate Tap")
        tap = Path(__file__).with_name("Tap.xum")
        for w in range(1, 33):
            for n in range(1, w + 2):
                with self.subTest(w=w, n=n):
                    job = subprocess.run([compiler, tap, "-P", f"W={w}", "-P", f"N={n}",
                                          "--emit", "signature"], capture_output=True,
                                         text=True, timeout=20)
                    if n > w:
                        self.assertNotEqual(job.returncode, 0)
                        self.assertIn("E_CONSTRAINT", job.stderr)
                        self.assertNotIn("NOTICE", job.stderr)
                        continue
                    self.assertEqual(job.returncode, 0, job.stderr)
                    self.assertEqual(json.loads(job.stdout)["outputs"]["q"]["width"], n)
                    silent = (w, n) in {(4, 1), (4, 2), (31, 9)}
                    self.assertEqual(len(job.stderr.splitlines()), int(not silent))
                    if not silent:
                        self.assertIn("NOTICE N_UNVERIFIED_PARAMS:", job.stderr)
