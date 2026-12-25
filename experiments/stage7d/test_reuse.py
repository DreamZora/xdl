"""Guard the fresh-state plan reuse protocol and paired reporting."""

from contextlib import redirect_stdout
import csv
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from . import reuse as r


def report(case, first):
    sample = dict(samples=r.CASES[case][0], nodes=100, slots=60, instructions=40, encoded_bytes=42,
                  capture="slots", arithmetic=r.expected_arithmetic(case), instrumented=False,
                  model_ns=1500, kernel_ns=1000000)
    return dict(first=first, fresh=[sample, sample | dict(model_ns=1000)],
                shared=[sample, sample | dict(model_ns=250)])


class Reuse(unittest.TestCase):
    def test_two_checked_runs_in_each_mode(self):
        def invoke(data):
            with patch.object(r.subprocess, "run") as run:
                run.return_value.stderr = b""
                run.return_value.stdout = json.dumps(data)
                row = r.trial("probe", None, "counter", "shared", 42)
                self.assertEqual(run.call_args.args[0][-1], "--repeat-reverse")
                return row

        self.assertEqual(invoke(report("counter", "shared"))["shared_2_model_ns"], 250)
        for key, value in (("slots", 61), ("instructions", 41), ("model_ns", 0),
                           ("instrumented", True), ("encoded_bytes", 1), ("kernel_ns", False)):
            data = report("counter", "shared")
            data["shared"][1][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                invoke(data)
        with self.assertRaisesRegex(ValueError, "order"):
            invoke(report("counter", "fresh"))
        with self.assertRaisesRegex(ValueError, "count"):
            invoke(report("counter", "shared") | {"shared": []})

    def test_balanced_pairs_and_complete_inventory(self):
        cases = r.workloads() + r.workloads("extended")
        meta = dict(rounds=10, sources=r.sources(cases), probe="a"*64,
                    encoded_bytes=dict.fromkeys(r.CASES, 42))
        rows = []
        for i, (case, (_, sha)) in enumerate(r.CASES.items()):
            for number in range(1, 11):
                first = r.MODES[(i+number-1) % 2]
                data = report(case, first)
                row = dict(case=case, round=number, first=first, vector_sha256=sha,
                           **{k: data["fresh"][0][k] for k in r.SHAPE})
                row.update({k: 1000 for k in r.DURATIONS})
                row["shared_2_model_ns"] = 250
                rows.append(row)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "reuse.csv"

            def summarize(data):
                with path.open("w", newline="") as f:
                    writer = csv.DictWriter(f, r.FIELDS, lineterminator="\n")
                    writer.writeheader()
                    writer.writerows(data)
                meta["csv_sha256"] = r.digest(path)
                path.with_suffix(".json").write_text(json.dumps(meta))
                with redirect_stdout(StringIO()) as out:
                    r.summary(path)
                return out.getvalue()

            output = summarize(rows)
            self.assertEqual(output.count("-75.0%"), 10)
            self.assertEqual(output.count("-37.5%"), 10)
            for key, value in (("first", "shared"), ("arithmetic", "biguint"),
                               ("slots", 61), ("vector_sha256", "bad")):
                with self.subTest(key=key), self.assertRaises(ValueError):
                    summarize([rows[0] | {key: value}, *rows[1:]])
            with self.assertRaisesRegex(ValueError, "rounds"):
                summarize(rows[:-1])
