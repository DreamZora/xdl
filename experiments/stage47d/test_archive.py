"""Recompute independent stimuli, clock counts, error coordinates and the stored prefix."""

from collections import Counter
import json
import unittest

from xumi_tools.contracts.monitor import Contract, inspect
from xumi_tools.contracts.replay import decode, digest, file_digest
from ..stage8c import Design
from ..stage8c.oracle import workload
from ..stage41bind.project import fault_targets
from ..stage41bind.traffic import reference
from .__main__ import HERE, ROOT
from .test_monitor import SIGNATURE, port


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        report = json.loads((HERE / "results.json").read_text())
        cls.cases, cls.refusals = report["cases"], report["refusals"]

    def test_all_paths(self):
        self.assertEqual(Counter(r["status"] for r in self.cases.values()),
                         dict(sampled=4, failed=11, unknown=1, incomplete=1, uncovered=5))
        for record in self.cases.values():
            self.assertEqual(record["kind"], "finite_trace")
            self.assertEqual(record["engine"], "interpreter")
            if record["first"]:
                self.assertEqual(record["replayed_rows"], record["bound"]["rows"])
                self.assertEqual(record["first"]["row"], record["replayed_rows"])
            elif record["status"] == "sampled":
                self.assertGreater(record["counts"]["hold"], 0)
                self.assertGreater(record["counts"]["cancel"], 0)
                self.assertFalse(record["open_hold"])
            elif record["status"] == "uncovered":
                self.assertTrue(record["missing"])
        self.assertEqual(set(self.refusals), {"changed_child", "changed_witness", "checker", "compiler",
                                             "foreign_field", "missing_setup", "overwrite", "params",
                                             "prefix", "source", "stimulus"})

    def test_depth_and_cancellation(self):
        for stages in (3, 4):
            key = f"pipe{stages}"
            events, transfers, totals = reference(stages)
            row = self.cases[key]
            self.assertEqual(row["stimulus"], digest(events))
            self.assertEqual(row["bound"], dict(rows=len(events), edges=len(events)//2))
            counts = row["counts"]
            self.assertEqual(counts["cancel"], len({x["reset"] for x in transfers if "reset" in x}))
            self.assertEqual(counts["cancelled_ids"], totals["cancelled"])
            self.assertEqual(counts["accepted"], counts["delivered"] + totals["cancelled"])
            self.assertEqual(counts["hold"], totals["output_blocked"])
            for kind, wanted in fault_targets(stages).items():
                if kind == "repin":
                    continue
                arm = "internal" if kind == "hold" else kind
                error = self.cases[key+"_"+arm]["first"]
                self.assertEqual(tuple(error[k] for k in ("index", "field", "expected", "actual")), wanted)
            glitch = self.cases[key+"_payload"]["first"]
            self.assertEqual((glitch["index"], glitch["trigger"]["index"], glitch["rule"]), (446, 445, "hold"))
            self.assertEqual(glitch["actual"], glitch["expected"] ^ 1)

    def test_actual_clock_and_bits(self):
        events, stats = workload(Design("Relay", 8, 4), quick=True)
        bound = self.cases["relay"]
        falling = sum(p["clk_dst"] > q["clk_dst"] for (p, _), (q, _) in zip(events, events[1:]))
        self.assertEqual(bound["bound"], dict(rows=len(events), edges=falling))
        self.assertEqual(bound["counts"]["delivered"], stats["totals"]["delivered"])
        self.assertEqual(bound["counts"]["hold"], stats["totals"]["blocked_output"])
        self.assertIsNone(bound["counts"]["accepted"])
        self.assertEqual(bound["binding"]["edge"], "falling")
        self.assertEqual(self.cases["unknown"]["first"]["bits"], dict(value=15, known=15))

    def test_standalone_prefix(self):
        capture = decode((HERE / "replace.prefix.json").read_text())
        self.assertEqual(capture["format"], "xdl-stream-prefix-v1")
        saved = capture["prefix"]
        self.assertEqual(capture["sha256"], digest(saved))
        self.assertIn(saved["mode"], ("sim", "events"))
        source = (HERE / "Replace.xum").relative_to(ROOT)
        self.assertEqual(saved["revision"]["sources"], {str(source.with_suffix(".xdl")): file_digest(ROOT / source)})
        expected = [decode(s) for s in (HERE / "elastic.jsonl").read_text().splitlines()]
        self.assertEqual(saved["stimulus"], digest(expected))
        self.assertEqual(saved["requests"], expected[:3])
        domain = dict(SIGNATURE["domains"]["rx"], reset=saved["result"]["binding"]["reset"])
        def local(kind="bit", width=1):
            return port("default", kind, width)
        signature = dict(domains=dict(default=domain),
                         inputs=dict(valid_in=local(), ready_out=local(), data_in=local("uint[8]", 8)),
                         outputs=dict(valid_out=local(), ready_in=local(), data_out=local("uint[8]", 8)))
        checked = inspect(signature, Contract(**saved["contract"]), saved["mode"],
                          saved["requests"], saved["trace"])
        self.assertEqual(checked, saved["result"])
        self.assertEqual(checked["first"], self.cases["replace"]["first"])
