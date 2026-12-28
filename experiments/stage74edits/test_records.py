"""Recompute the paired evidence and reject faulted responses even after rehashing."""
from copy import deepcopy
import gzip
import json
from tempfile import TemporaryDirectory
from pathlib import Path
import unittest

from . import HERE, VERSIONS, sha, wire
from .report import check, summarize


class EvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sample = json.loads(gzip.decompress((HERE/"paired/samples.json.gz").read_bytes()))

    def test_published_pairs(self):
        control = check(HERE/"repeat")
        paired = check(HERE/"paired")
        self.assertEqual(control["compilers"]["reference"], control["compilers"]["candidate"])
        self.assertEqual(control["compilers"]["reference"], paired["compilers"]["reference"])
        self.assertEqual(paired["compilers"], dict(
            reference="5011bb6bf4b8302698572d7b216deaf83d9b51e46974fb496756e112115ea616",
            candidate="8cdc11ce553c3ae03ef9508cc84541b98d8ac13872f7d3f7a96f273c18f6c2de"))
        self.assertEqual(control["host"]["cpu"], paired["host"]["cpu"])
        self.assertEqual(control["feedback"], paired["feedback"])
        for summary in (paired, control):
            self.assertTrue(summary["complete"])
            self.assertEqual(summary["measurements"], 4244)
            self.assertEqual(len(summary["cases"]), 21)
            for version in VERSIONS:
                points = summary["checkpoints"][version]
                self.assertEqual([p["edit"] for p in points], [*range(0, 1001, 100), 1010])
                self.assertEqual(points[-1]["rebuilt"], 1215)
                self.assertEqual(points[-1]["recovered"], 101)
        for case, stats in paired["cases"].items():
            observed = stats["checked_ns"]
            noise = control["cases"][case]["checked_ns"]["paired_median_abs_change"]
            self.assertLess(abs(observed["paired_median_ratio"]-1), noise)
            self.assertFalse(observed["review"])
            self.assertFalse(stats["response_ns"]["review"])

    def test_unpaired_or_reordered_rejected(self):
        data = deepcopy(self.sample)
        rows = data["rows"]
        rows[2], rows[3] = rows[3], rows[2]
        with self.assertRaisesRegex(ValueError, "wrong round order"):
            summarize(data)
        rows.pop()
        with self.assertRaisesRegex(ValueError, "missing measurements"):
            summarize(data)

    def test_stale_feedback_rejected(self):
        for step, message in (("image", "sample"), ("budget", "timing"), ("repair", "invalidation"),
                              ("error", "diagnostic"), ("width", "bindings")):
            with self.subTest(step=step):
                data = deepcopy(self.sample)
                row = next(r for r in data["rows"] if r["step"] == step and r["mode"] == "hot")
                reply = json.loads(data["replies"][row["response"]])
                if step == "image":
                    reply["trace"][0]["after"]["data"] = 2
                elif step == "budget":
                    for port in reply["artifacts"]["timing"]["io_budgets"]:
                        if port["port"] == "count":
                            port["max_ns"] = "1"
                elif step == "repair":
                    reply["timing_rebound"] = True
                elif step == "width":
                    reply["artifacts"]["timing"]["clock_bindings"][0]["definition"] = "Counter$W$8"
                else:
                    reply["diagnostic"]["primary"]["line"] += 1
                raw = wire(reply)
                row.update(response=sha(raw), response_bytes=len(raw))
                data["replies"][sha(raw)] = raw.decode()
                with self.assertRaisesRegex(ValueError, message):
                    summarize(data)

    def test_retained_summary_and_lengths(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            samples = root/"samples.json.gz"
            samples.write_bytes((HERE/"paired/samples.json.gz").read_bytes())
            reduced = json.loads((HERE/"paired/summary.json").read_text())
            reduced["cases"]["error.hot"]["reference"]["response_ns"]["p95"] += 1
            (root/"summary.json").write_bytes(wire(reduced))
            with self.assertRaisesRegex(ValueError, "stale edit summary"):
                check(root)
            samples.write_bytes(samples.read_bytes()[:-1])
            with self.assertRaisesRegex(ValueError, "changed samples"):
                check(root)
        data = deepcopy(self.sample)
        data["rows"][2]["request_bytes"] += 1
        with self.assertRaisesRegex(ValueError, "invalid measurement"):
            summarize(data)
