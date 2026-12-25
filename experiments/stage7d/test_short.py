"""Guard the cold two-sample boundary, matched order and P95 threshold."""

from contextlib import redirect_stdout
import csv
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from . import short


class ShortReplay(unittest.TestCase):
    def test_exit_and_both_observations_and_completion_are_required(self):
        expected = b"first\nsecond\n" + short.completion("interpreter", 2)

        def execute(output, extra=""):
            body = f"import sys;sys.stdout.buffer.write({output!r});{extra}"
            return short.trial([sys.executable, "-c", body], None, expected)

        self.assertGreater(execute(expected), 0)
        for bad in [expected[1:], expected.replace(b"second", b"wrong"), b"first\nsecond\n",
                    expected + b"x", expected.replace(b'"checked":0', b'"checked":2')]:
            with self.subTest(output=bad), self.assertRaises(ValueError):
                execute(bad)
        with self.assertRaises(ValueError):
            execute(expected, "print('!',file=sys.stderr)")
        with self.assertRaises(subprocess.CalledProcessError):
            execute(expected, "sys.exit(1)")

    def test_report_rejects_unbalanced_schedule_changed_inputs_and_truncation(self):
        cases = short.workloads() + short.workloads("extended")
        refs = {c.name: short.reference(c) for c in cases}
        self.assertEqual(set(refs), set(short.CASES))
        self.assertEqual(len({m["expected_sha256"] for m in refs.values()}), len(cases))
        meta = dict(rounds=short.ROUNDS, baseline="a"*64, candidate="b"*64,
                    cpus=[1], versions=["old", "new"], sources=short.sources(cases), cases=refs)
        rows = []
        for i, case in enumerate(cases):
            for r in range(short.ROUNDS):
                # Exactly +5% is allowed. A wide old MAD can raise the threshold.
                old = 100 if i != 2 else (90, 110)[r % 2]
                new = 105 if i == 0 else (126 if i == 2 else 106)
                rows.append([case.name, r+1, short.BUILDS[(r+i) % 2], old, new])
        with TemporaryDirectory() as tmp, patch.object(short, "reference", lambda c: refs[c.name]):
            path = Path(tmp) / "short.csv"

            def report(data, **updates):
                with path.open("w", newline="") as f:
                    csv.writer(f).writerows([short.FIELDS, *data])
                manifest = meta | {"csv_sha256": short.digest(path)} | updates
                path.with_suffix(".json").write_text(json.dumps(manifest))
                out = StringIO()
                with redirect_stdout(out):
                    short.summary(path)
                return out.getvalue()

            table = report(rows)
            self.assertIn("| +5.0% | 否 |", table)
            self.assertIn("| 30.0% | +14.5% | 否 |", table)
            self.assertEqual(table.count("| +6.0% | 是 |"), 8)
            for bad in (rows[:-1], rows[::-1], [rows[0], *rows],
                        [[*rows[0][:2], "candidate", 100, 106], *rows[1:]],
                        [[*rows[0][:3], 0, 106], *rows[1:]]):
                with self.assertRaises(ValueError):
                    report(bad)
            for update in [dict(csv_sha256="0"*64), dict(candidate="x"), dict(rounds=4),
                           dict(sources={}), dict(cases=refs | {"fifo2": refs["counter"]})]:
                with self.subTest(keys=list(update)), self.assertRaises(ValueError):
                    report(rows, **update)
