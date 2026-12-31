"""Offline checks for the independent answer, expected signals and recorded evidence."""

import json
from pathlib import Path
import unittest

from xumi_tools.project import digest
from . import cases, HERE, HOLDOUT, reference
from .__main__ import FIRST, MODES, RC2, SEAL, TOOLS, seal
from .replay import compare_rows, DIFFERENCES, EMITS, FAILURES


class Acceptance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        seal()
        cls.report = json.loads((HERE / "results.json").read_bytes())
        cls.sequence = cls.report["sequence"]
        cls.edits = cls.sequence["edits"]

    def test_identity_and_sequence(self):
        report = self.report
        self.assertEqual((report["seal"], report["first"], report["compiler"], report["tools"]),
                         (SEAL, FIRST, RC2, TOOLS))
        project = HOLDOUT / "project"
        all_cases = cases(project, False) | cases(project, True)
        self.assertEqual(list(all_cases), self.sequence["order"])
        self.assertEqual(self.edits.keys(), all_cases.keys())
        self.assertEqual(self.sequence["initial"]["project"]["lock"], digest(project / "xdl.lock"))
        self.assertEqual(sum(Path(f).suffix == ".xdl" for f in all_cases["modified"]), 6)
        for name, result in self.edits.items():
            self.assertEqual(result["restore_reused_plan"], name in FAILURES)
            self.assertEqual(result["restore_definitions"], result.get("rebuilt", []))
            if name in FAILURES:
                self.assertEqual(result["diagnostic"]["code"], FAILURES[name])
                self.assertEqual(result["project"]["write_lock"], FAILURES[name])
            if name in DIFFERENCES:
                sample, pins = DIFFERENCES[name]
                self.assertEqual(result["affected"], pins)
                event = result["diagnostic"]["event"]
                self.assertEqual((event["index"], event["phase"]), (sample, "after"))
                self.assertEqual([event["expected"], event["actual"]], pins[event["signal"]])
                self.assertEqual(result["project"]["write_lock"], "E_MISMATCH")

    def test_oracle(self):
        rows = {}
        for mode in ("initial", "modified", "disabled"):
            record = self.edits[mode] if mode == "modified" else self.sequence[mode]
            rows[mode] = list(reference().vectors(mode))
            before, trace = None, []
            for index, row in enumerate(rows[mode], 1):
                trace.append(dict(sample=index, before=before, after=row["expect"]))
                before = row["expect"]
            trace.append(dict(checked=10101, samples=10101, engine="interpreter", status="ok"))
            self.assertEqual(record["samples"], 10101)
            self.assertEqual(record["artifacts"].keys(), set(EMITS))
            self.assertEqual(record["trace"], compare_rows(rows[mode], trace))
        self.assertEqual(self.sequence["disabled"]["artifacts"], self.edits["modified"]["artifacts"])
        self.assertEqual(self.sequence["disabled"]["trace"], self.sequence["initial"]["trace"])

    def test_early_or_partial_divergence(self):
        rows = list(reference().vectors("initial"))[:2]
        trace = [dict(sample=1, before=None, after=rows[0]["expect"]),
                 dict(sample=2, before=rows[0]["expect"], after=dict(rows[1]["expect"], loaded=2)),
                 dict(samples=2, checked=0, engine="interpreter", status="ok")]
        with self.assertRaises(ValueError):
            compare_rows(rows, trace, failed="tie")
        trace[1]["after"]["owner"] = 2
        compare_rows(rows, trace, failed="tie")
        trace[1]["before"] = None
        with self.assertRaises(ValueError):
            compare_rows(rows, trace, failed="tie")

    def test_lsp(self):
        sessions = self.report["lsp"]
        self.assertEqual(sessions.keys(), set(MODES))
        for log in sessions.values():
            self.assertEqual(log, sessions["process"])
            self.assertEqual(log.keys(), self.edits.keys() | {"overlay_candidate"})
            self.assertEqual(sum(row["replies"] for row in log.values()), 549)

    def test_hardware(self):
        runs = self.report["hardware"]
        for mode in ("initial", "modified", "disabled"):
            run = runs[mode]
            self.assertEqual((run["samples"], run["before"], run["after"]), (10101, 10100, 10101))
            self.assertEqual(run["outputs"].keys(), {"sv", "v", "rtlil", "gates"})
            for fmt, data in run["outputs"].items():
                self.assertEqual((data["state_bits"], data["flops"]), (21, 21))
                self.assertEqual(data["combinational"], sum(data["cells"].values()) - 21)
                self.assertEqual(data["trace"], run["outputs"]["sv"]["trace"])
                if mode == "disabled":
                    old = runs["initial"]["outputs"][fmt]
                    new = runs["modified"]["outputs"][fmt]
                    self.assertNotEqual(new["trace"], old["trace"])
                    self.assertEqual(data, dict(new, trace=old["trace"]))
                    self.assertEqual(new["combinational"] - old["combinational"], 5)
