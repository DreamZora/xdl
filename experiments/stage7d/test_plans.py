"""Keep plan comparisons tied to the same ordinary graph and full checked vectors."""

from contextlib import redirect_stdout
import csv
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from . import plans as p


class Plans(unittest.TestCase):
    def test_probe_requires_checked_ordinary_slot_replay(self):
        raw = dict.fromkeys(p.ORDINARY, 1) | dict(
            capture="slots", arithmetic="u64", instrumented=False, samples=p.CASES["counter"][0])

        def invoke(**changes):
            result = json.dumps(raw | changes), b"", 987, 123
            with patch.object(p, "run", return_value=result):
                return p.ordinary("probe", None, "counter", 1)

        self.assertEqual(invoke()["slots"], "")
        self.assertEqual(invoke(instructions=0)["instructions"], 0)
        self.assertEqual(invoke()["peak_kib"], 123)
        for key, value in (("instrumented", True), ("samples", 1), ("capture", "maps"),
                           ("arithmetic", "biguint"), ("encoded_bytes", 2), ("slots", -1),
                           ("instructions", False), ("model_ns", 0), ("kernel_ns", 0)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                invoke(**{key: value})

    def test_order_counts_and_report(self):
        cases = p.workloads() + p.workloads("extended")
        meta = dict(rounds=10, sources=p.sources(cases), encoded_bytes=dict.fromkeys(p.CASES, 1),
                    **dict.fromkeys(p.BUILDS, "a"*64))
        rows = []
        for i, (name, (n, sha)) in enumerate(p.CASES.items()):
            for r in range(10):
                for build, model, kernel, slots in (("baseline", 1000, 200, ""),
                                                    ("candidate", 1100, 100, 20)):
                    row = dict.fromkeys(p.FIELDS, 1)
                    row.update(case=name, round=r+1, first=p.BUILDS[(i+r) % 2], build=build,
                               samples=n, vector_sha256=sha, arithmetic=p.expected_arithmetic(name),
                               capture="slots", model_ns=model, kernel_ns=kernel, slots=slots)
                    rows.append(row)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "plans.csv"

            def report(data):
                with path.open("w", newline="") as f:
                    writer = csv.DictWriter(f, p.FIELDS, lineterminator="\n")
                    writer.writeheader()
                    writer.writerows(data)
                meta["csv_sha256"] = p.digest(path)
                path.with_suffix(".json").write_text(json.dumps(meta))
                with redirect_stdout(StringIO()) as out:
                    p.summary(path)
                return out.getvalue()

            table = report(rows)
            for label in ("+10.0%", "-50.0%", "— / 20"):
                self.assertEqual(table.count(label), 10)
            path.write_text("")
            with self.assertRaisesRegex(ValueError, "digest"):
                p.summary(path)
            for key, value in (("slots", 3), ("instructions", 2), ("nodes", 2),
                               ("first", "candidate"), ("vector_sha256", "changed")):
                with self.subTest(key=key), self.assertRaises(ValueError):
                    report([rows[0] | {key: value}, *rows[1:]])
            with self.assertRaisesRegex(ValueError, "rounds"):
                report(rows[:-1])
