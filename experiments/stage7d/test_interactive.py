"""Regression guards for the live pipe, exact error prefix and measurement inventory."""

from contextlib import redirect_stdout
import csv
from io import StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from .interactive import (BUILDS, FIELDS, ROUNDS, digest, exchange, inputs,
                          percentiles, schedule, streams, summarize)


class LiveReplies(unittest.TestCase):
    def test_independent_prefix_and_fault(self):
        tests = streams()
        identities = [
            (5, 4, "5559adb41b4e6f5f4dd19dbe2655142899f112e0307415a9fdf9435fb999c885"),
            (17, 6, "d222fa0b4eaa289c2da1aa57d61d31c7b79d579116086b71389d3914f8f654b8"),
            (35, 9, "8650a12879f057302a5e49f704549b1a7e426ec8de448c26c78bb7aa3f8b4543"),
        ]
        for test, (n, bad, digest_) in zip(tests, identities, strict=True):
            self.assertEqual((len(test.normal), len(test.failure)), (n, bad))
            self.assertEqual(inputs(tests)["cases"][test.case.name]["checked_sha256"], digest_)
            self.assertEqual(test.normal[:bad-1], test.failure[:-1])
            self.assertNotEqual(test.normal[bad-1][0], test.failure[-1][0])
            self.assertIn(f"E_MISMATCH: sample {bad} ".encode(), test.failure[-1][1])

    def test_no_eof_or_partial_reply(self):
        # Simulate a compiler waiting for EOF after outputting half a line.
        cmd = [sys.executable, "-c", "import sys;input();print('x', end='', flush=True);sys.stdin.read()"]
        with self.assertRaises(TimeoutError):
            exchange(cmd, [(b"1\n", b"xy\n")] * 2, False, timeout=0.25)

    def test_bad_compiler_cannot_count_as_fault(self):
        rows = [(b"a\n", b"reply\n"), (b"b\n", b"fault\n")]
        body = "import sys;input();print('reply', flush=True);input();print('fault', file=sys.stderr);"
        for suffix in ["sys.exit(0)", "print('ok');sys.exit(1)", "print('!',file=sys.stderr);sys.exit(1)"]:
            with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                exchange([sys.executable, "-c", body + suffix], rows, True)


class Report(unittest.TestCase):
    def test_nearest_rank_and_inventory(self):
        self.assertEqual(percentiles(range(1, 102)), (51, 96))
        self.assertEqual(percentiles(range(1, 1011)), (505.5, 960))
        tests = streams()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "probe.csv"
            data = [key + [1000 if key[-1] == "baseline" else 1100] * 4
                    for _, key in schedule(tests, ROUNDS)]

            def report(rows, rounds=ROUNDS):
                with path.open("w") as f:
                    csv.writer(f).writerows([FIELDS, *rows])
                meta = dict(rounds=rounds, csv_sha256=digest(path), **inputs(tests),
                            **{name: "0"*64 for name in BUILDS})
                path.with_suffix(".json").write_text(json.dumps(meta))
                out = StringIO()
                with redirect_stdout(out):
                    summarize(path)
                return out.getvalue()

            self.assertEqual(report(data).count("| +10.0% | 是 |"), 12)
            with self.assertRaises(ValueError):
                report(data, 1)
            with self.assertRaises(ValueError):
                report(data, 1010)
            repeat = [key + [1000] * 4 for _, key in schedule(tests, 1010)]
            self.assertEqual(report(repeat, 1010).count("| +0.0% | 否 |"), 12)
            for bad in (data[:-1], data[::-1], [data[0], *data[:-1]]):
                with self.assertRaises(ValueError):
                    report(bad)
