"""Offline check of the raw samples, workload identities and controls."""
from collections import Counter
import csv
import json
from tempfile import TemporaryDirectory
from pathlib import Path
import unittest

from . import DEPTHS, HERE, ROUNDS, VARIANTS, config, digest, schedule, summarize
from .__main__ import expected_output, prepare, sha256
from .control import report


def records(name, strings):
    with (HERE/name).open() as f:
        return [{k: v if k in strings else int(v) for k, v in r.items()} for r in csv.DictReader(f)]


class Timings(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((HERE/"report.json").read_bytes())
        cls.rows = records("samples.csv", {"variant"})
        cls.controls = records("control.csv", {"mode", "first", "default_sha", "word_sha"})

    def test_workloads(self):
        hx = json.loads((HERE.parent/"stage39b"/"results.json").read_bytes())["cases"]
        self.assertEqual(self.data["probe"], digest(HERE.parents[1]/"examples/forward_cost.rs"))
        for depth in DEPTHS:
            for variant in VARIANTS:
                with self.subTest(depth=depth, name=variant), TemporaryDirectory() as tmp:
                    work = Path(tmp)
                    prepare(work, depth, manual=variant == "manual_sv")
                    case = self.data["cases"][f"{depth}/{variant}"]
                    files = hx[f"{depth}_{variant}"]["sha256"]
                    for name, field in (("Ram.xdl", "source"), ("data.hex", "image"), ("checks.jsonl", "trace")):
                        self.assertEqual(case[field], digest(work/name))
                        self.assertEqual(case[field], files[name])
                    self.assertEqual(case["sha256"], files["ram.sv" if config(variant)[1] == "sv" else "ram.il"])
                    self.assertEqual(case["cli_output"], sha256(expected_output(work)).hexdigest())

    def test_schedule_and_tails(self):
        self.assertEqual(self.data["rounds"], ROUNDS)
        self.assertEqual(self.data["samples"], digest(HERE/"samples.csv"))
        self.assertEqual(len(self.rows), 300)
        self.assertEqual(summarize(self.rows, self.data["cases"], ROUNDS), self.data["summary"])
        for depth in DEPTHS:
            for variant in VARIANTS:
                positions = Counter(i % 5 for i, (_, d, v) in enumerate(schedule(ROUNDS))
                                    if (d, v) == (depth, variant))
                self.assertEqual(positions, Counter({i: 4 for i in range(5)}))

    def test_control(self):
        self.assertEqual(len(list(report(self.controls))), 18)
        for row in self.controls:
            if row["mode"] == "native":
                for key, label in (("word", "forward_il"), ("default", "default_il")):
                    self.assertEqual(row[key+"_sha"], self.data["cases"][f"{row['depth']}/{label}"]["sha256"])

    def test_bad_runs_fail(self):
        with self.assertRaisesRegex(ValueError, "missing"):
            summarize(self.rows[1:], self.data["cases"], ROUNDS)
        with self.assertRaisesRegex(ValueError, "build"):
            cases = self.data["cases"].copy()
            cases["8/forward_il"] = cases["8/default_il"]
            summarize(self.rows, cases, ROUNDS)
        controls = self.controls.copy()
        controls[0] = dict(controls[0], word_sha=controls[0]["default_sha"])
        with self.assertRaisesRegex(ValueError, "emission"):
            list(report(controls))
