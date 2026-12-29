"""Cross-check admission, edits, program selection and every timing decision."""
from copy import deepcopy
import unittest

from ..stage83legacy import read
from ..stage87cold.report import SECOND, tools as previous
from ..stage87mixed.report import decide
from . import HERE
from .identity import after_edits
from .report import CONTROLS, EDITS, check_pair, report, review_gate


class Windows(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gate = read(HERE / "gate.json")
        cls.data = read(HERE / "samples.json.gz")
        cls.prior = read(SECOND / "samples.json.gz")
        cls.summary = report()

    def test_edit_window_must_be_earlier_and_identical(self):
        edit = read(EDITS)
        after_edits(edit, self.gate)
        wrong = dict(edit, programs=dict(edit["programs"], B=previous(SECOND)["fast"]))
        with self.assertRaisesRegex(ValueError, "different edit program"):
            after_edits(wrong, self.gate)
        with self.assertRaisesRegex(ValueError, "not finished"):
            after_edits(edit, dict(self.gate, time_ns=0))
        for key in ("edit_sha256", "controls_sha256"):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "changed control"):
                review_gate(self.gate | {key: ""}, CONTROLS, EDITS)

    def test_no_earlier_program_or_trimmed_control(self):
        data = self.data
        for key in ("inputs", "controls", "timed"):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "changed"):
                check_pair(self.gate, self.prior, data | {key: {}})
        with self.assertRaisesRegex(ValueError, "wrong program"):
            check_pair(self.gate, self.prior, data | {"tools": self.prior["tools"]})
        for gate in (dict(self.gate, load1=12),
                     dict(self.gate, time_ns=data["intervals"]["10"]["start_ns"])):
            with self.assertRaisesRegex(ValueError, "admission"):
                check_pair(gate, self.prior, data)

    def test_complete_matched_replay(self):
        s = self.summary
        self.assertEqual(s["samples_sha256"],
                         "b60623175d2173a05291ae2864f495833e64da6321e2e4c69f151326d18ee7bb")
        self.assertEqual(s["decision"], dict(trial_pass=True, risks=[], long_not_confirmed=[]))
        self.assertEqual((s["processes"], s["timed_requests"], s["matched_observations"]),
                         (3060, 21420, 88381368))
        entries = [item for cases in s["windows"].values()
                   for stages in cases.values() for item in stages.values()]
        self.assertEqual(len(entries), 70)
        self.assertEqual(sum("cpu" in item and "wall" in item for item in entries), 20)
        self.assertTrue(all("tail" in item and "peak" in item for item in entries))

    def test_each_trial_fails_independently(self):
        windows = deepcopy(self.summary["windows"])
        for cases in windows.values():
            for stages in cases.values():
                for item in stages.values():
                    for key in ("tail", "peak"):
                        item[key]["risk"] = False
                    for metric in ("wall", "cpu"):
                        if metric in item:
                            item[metric]["faster"] = True
        self.assertTrue(decide(windows)["trial_pass"])
        for phase, key in (("source", "tail"), ("reuse", "peak"), ("again", "cpu"),
                           ("long", "wall")):
            fault = deepcopy(windows)
            field = "risk" if key in ("peak", "tail") else "faster"
            fault["12"]["mixed"][phase][key][field] = field == "risk"
            self.assertFalse(decide(fault)["trial_pass"])
