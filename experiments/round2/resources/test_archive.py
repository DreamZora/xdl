"""Check the committed full run against both pinned experiments without external tools."""
import json
from pathlib import Path
import unittest

from .__main__ import FROZEN, evidence
from .report import TARGETS


class FrozenRun(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads(Path(__file__).with_name("results.json").read_text())
        cls.runs = cls.data["runs"]
        cls.refs = evidence()

    def test_inputs_and_cost_pairs(self):
        self.assertEqual(self.data["archives"], {key: list(v) for key, v in FROZEN.items()})
        self.assertEqual(self.data["hardware"], "archive+rerun")
        self.assertEqual(self.data["rounds"], 101)
        for test, label in [("conv", "mirror"), ("conv", "shared"),
                            ("depth", "after"), ("image", "after")]:
            row = self.runs[test][label]
            times = row["cost"]["samples_ns"]
            self.assertEqual(len(times), 101)
            self.assertTrue(all(len(t) == 3 and min(t) > 0 for t in times))
            self.assertGreater(row["cost"]["report_bytes"], 0)

    def test_ram_state_and_image(self):
        for name, increase in (("depth", 16), ("image", 0)):
            steps = self.runs[name]
            self.assertEqual(steps["before"]["artifacts_sha256"], steps["undo"]["artifacts_sha256"])
            self.assertEqual(steps["after"]["changes"]["delta"]["storage_bits"], increase)
            self.assertEqual(set(steps["after"]["changes"]["edits"]), {"Ram.cells"})
            for phase in ("before", "after"):
                saved = self.refs["ram"]["edits"][name][phase]
                live = steps[phase]
                self.assertEqual(saved["artifacts_sha256"], live["artifacts_sha256"])
                for t in TARGETS:
                    raw = saved["counts"][t]
                    actual = live["synthesis"]["measured"][t]
                    self.assertEqual(raw | dict(post_minus_estimate=raw["mapped_flop_error"]), actual)
                    self.assertNotEqual(steps["before"]["outputs"][t], steps["after"]["outputs"][t])

    def test_do_not_charge_copies_to_synthesized_state(self):
        steps = self.runs["conv"]
        refs = self.refs["conv"]["snapshots"]
        for name in ("base", "shared", "mirror"):
            self.assertEqual(steps[name]["artifacts_sha256"], refs[name]["artifacts_sha256"])
        for name in ("undo_shared", "undo_bank"):
            self.assertEqual(steps[name]["artifacts_sha256"], refs["base"]["artifacts_sha256"])
        self.assertEqual(steps["bad_bank"]["code"], "E_RAM")
        self.assertEqual(steps["fix_bank"]["rebuilt"], [])
        self.assertEqual(len(steps["shared"]["direct"]), 16)
        self.assertEqual(len(steps["shared"]["rebuilt"]), 5)
        self.assertFalse(steps["shared"]["changes"]["edits"])
        mirror = steps["mirror"]
        self.assertEqual(mirror["rebuilt"], ["Conv", "TileQueue"])
        self.assertEqual(set(mirror["changes"]["edits"]), {"Conv.queue.mirror"})
        self.assertEqual(len(mirror["changes"]["moved"]), 7)
        self.assertEqual(mirror["changes"]["delta"]["storage_bits"], 64)
        for name in ("base", "mirror"):
            local = steps[name]["synthesis"]
            self.assertEqual(local["path"], "Conv.queue")
            for t in TARGETS:
                counts = local["measured"][t]
                frozen = refs[f"{name}_queue"][t]
                self.assertEqual(counts["mapped_flops"], frozen["mapped_flops"])
                self.assertEqual(counts["mapped_comb_cells"], frozen["mapped_comb"])
                self.assertEqual(counts["shared_bits"], 64 if name == "mirror" else None)
                self.assertEqual(counts["post_minus_estimate"], counts["mapped_flops"] - local["estimated"])
