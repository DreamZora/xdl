import json
from pathlib import Path
import unittest

from .runner import A, B, TARGETS, compare, observations


class ResourceEdits(unittest.TestCase):
    def setUp(self):
        self.edits = json.loads(Path(__file__).with_name("results.json").read_text())["edits"]

    def test_old_word_and_partial_write_survive_reset(self):
        for image, readback in ((A, 5), (B, 245)):
            rows = observations(None, image)
            self.assertEqual(rows[4]["after"]["q"]["value"], image[1])
            self.assertEqual(rows[-1]["after"]["q"], dict(value=readback, known=255))

    def test_archive_deltas_and_stale_artifacts(self):
        self.assertEqual(set(self.edits), {"depth", "image"})
        for trial in self.edits.values():
            a, b = trial["before"], trial["after"]
            self.assertEqual(compare(a, b), trial["delta"])
            self.assertNotEqual(a["artifacts_sha256"], b["artifacts_sha256"])
            self.assertEqual(len(trial["report_ns"]), 3)
            self.assertEqual(len(trial["rejected"]), 2)
            for rejected in trial["rejected"]:
                self.assertIn("E_STALE_MAP", rejected["map"])
                for t in TARGETS:
                    self.assertIn(f"E_STALE_RTL: {t}", rejected[t])
            for snapshot in (a, b):
                bits = 8 * snapshot["params"]["D"]
                self.assertEqual(snapshot["estimate"]["memory_bits"], bits)
                for t in TARGETS:
                    c = snapshot["counts"][t]
                    self.assertEqual(c["raw_flops"] + c["raw_memory_bits"], bits + 8)
                    self.assertEqual(c["raw_read_ports"], int(t != "gates"))
                    self.assertEqual(c["raw_write_ports"], int(t != "gates"))
                    self.assertEqual(c["mapped_flop_error"], c["mapped_flops"] - bits - 8)

    def test_init_and_depth_are_distinct_edits(self):
        image = self.edits["image"]
        self.assertNotEqual(image["before"]["images"], image["after"]["images"])
        self.assertEqual(image["before"]["counts"], image["after"]["counts"])
        depth = self.edits["depth"]["delta"]
        self.assertEqual(depth["estimate"]["address_bits"], 1)
        for t in TARGETS:
            costs = depth["counts"][t]
            self.assertEqual(costs["mapped_flops"], 16)
            self.assertEqual(costs["mapped_comb_cells"], 48 if t == "gates" else 43)

    def test_one_stale_output_or_missing_counter_is_rejected(self):
        image = self.edits["image"]
        a, b = image["before"], image["after"]
        del b["counts"]["sv"]["raw_memory_bits"]
        with self.assertRaisesRegex(ValueError, "incomplete"):
            compare(a, b)
        b["outputs"]["gates"] = a["outputs"]["gates"]
        with self.assertRaisesRegex(ValueError, "stale"):
            compare(a, b)
