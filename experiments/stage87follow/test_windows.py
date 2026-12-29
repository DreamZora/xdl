"""Check the new binary against the previous inputs without pooling windows."""
import unittest

from ..stage83legacy import read
from ..stage87paired import HERE as PREVIOUS
from . import CONTROLS, EDITS, HERE
from .report import admit, compare, report
from .source import source_rows


class Window(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = read(HERE / "samples.json.gz")
        cls.prior = read(PREVIOUS / "samples.json.gz")
        cls.gate = read(HERE / "gate.json")

    def test_preconditions(self):
        for gate in (dict(self.gate, controls=""), dict(self.gate, edit_window=""),
                     dict(self.gate, load1=12), dict(self.gate, time_ns=0)):
            with self.subTest(gate=gate), self.assertRaises(ValueError):
                admit(gate, CONTROLS, EDITS)

    def test_rejects_old_binary_and_edited_trajectory(self):
        for key in ("inputs", "controls", "timed"):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "changed"):
                compare(self.prior, self.data | {key: {}}, self.gate)
        with self.assertRaisesRegex(ValueError, "program swap"):
            compare(self.prior, self.data | {"tools": self.prior["tools"]}, self.gate)
        with self.assertRaisesRegex(ValueError, "acquisition order"):
            compare(self.prior, self.data,
                    dict(self.gate, time_ns=self.data["intervals"]["10"]["start_ns"]))

    def test_every_observation_and_decision(self):
        result = report()
        self.assertEqual((result["timed_requests"], result["processes"]), (21420, 3060))
        self.assertEqual(result["matched_observations"], 88381368)
        items = [point for groups in result["windows"].values()
                 for positions in groups.values() for point in positions.values()]
        self.assertEqual(len(items), 70)
        self.assertTrue(all("tail" in item and "peak" in item for item in items))
        self.assertEqual(sum("wall" in item and "cpu" in item for item in items), 20)
        self.assertEqual(result["sample_sha256"],
                         "188bea9bd31c9b016699826738575ee20d1cbfe55d4062f2986cb97fc376ec59")
        self.assertEqual(result["decision"], dict(long_not_confirmed=[],
                         risks=[["10", "held", "source", "tail"]], trial_pass=False))

    def test_same_source_only_request_in_six_positions(self):
        groups = source_rows(self.data)["groups"]
        self.assertEqual(len(groups), 6)
        self.assertEqual([k for k, g in groups.items() if g["risk"]], ["10.held"])
        high = groups["10.held"]
        self.assertEqual([len(high["over"][v]) for v in ("base", "repeat", "fast")], [4, 3, 7])
        item = high["points"]["fast"]
        self.assertEqual((item["p95"], item["round"], item["position"]), (400479, 101, 2))
        changed = dict(self.data["timed"]["held"], source=["different", "request"])
        with self.assertRaisesRegex(ValueError, "different source-only"):
            source_rows(self.data | {"timed": self.data["timed"] | {"held": changed}})
