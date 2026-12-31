"""Offline replay of the transaction oracle and the frozen digital evidence."""
from hashlib import sha256
import json
import unittest

from extensions.ihp.sg13g2.engine.timing.sg13g2 import LIBRARIES, REGISTER
from ..stage5.runner import edit
from ..syntax.check import packed
from . import DUT, HERE, PROJECT, reference
from .__main__ import FAULTS, outputs


class EventMeter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.events, cls.counts = reference()
        cls.report = json.loads((HERE / "results.json").read_bytes())

    def test_held_forward_and_return(self):
        for event, values in [(1, "xxxxxxxx"), (2, "1x000xxx"), (6, "10000000"),
                              (10, "00001000"), (46, "00001000"), (50, "01001000"),
                              (70, "01001000"), (74, "00001001"), (110, "00001001"),
                              (114, "10001001"), (118, "00010001")]:
            self.assertEqual(outputs(self.events[event-1][1]), values, event)

    def test_full_transfer_count(self):
        self.assertEqual(self.report["transfers"], self.counts)
        self.assertEqual(self.counts, dict(accepted=134, delivered=134, credits=134,
                                           both=278, simultaneous_accept=72, simultaneous_delivery=54,
                                           blocked=27, busy=700))
        for key in ("sent", "received"):
            pairs = zip(self.events, self.events[1:])
            self.assertEqual(sum(a[key] == 7 and b[key] == 0 for (_, a), (_, b) in pairs), 16)
        self.assertEqual(outputs(self.events[-1][1]), "10000000")

    def test_on_disk_inputs_and_faults(self):
        self.assertEqual(len(self.events), 12484)
        self.assertEqual(self.report["events"], len(self.events))
        stimuli = "".join(packed(DUT.inputs, event)+"\n" for event, _ in self.events)
        cases = self.report["cases"]
        self.assertEqual(cases.keys(), {"original", *FAULTS})
        for name, case in cases.items():
            self.assertEqual(case["stimuli"], sha256(stimuli.encode()).hexdigest())
            self.assertEqual(case["files"].keys(), {"sv", "v", "rtlil", "gates"})
            for src in ("Toggle.xum", "EventMeter.xum"):
                text = (PROJECT / src).read_text()
                if name != "original" and FAULTS[name][0] == src:
                    text = edit(text, *FAULTS[name][1:])
                self.assertEqual(case["sources"][src], sha256(text.encode()).hexdigest())
        self.assertIsNone(cases["original"]["first"])
        self.assertEqual(cases["original"]["errors"], 0)
        self.assertEqual(self.report["bypass"], "E_CDC")
        for name, event, observed, errors in (("busy", 10, "10001000", 11080),
                                              ("drop", 54, "00001000", 12424),
                                              ("count", 54, "01001001", 10140)):
            self.assertEqual(cases[name]["errors"], errors)
            self.assertEqual(cases[name]["first"], dict(
                event=event, actual=observed, expected=outputs(self.events[event-1][1])))

    def test_mapped_functions(self):
        views = self.report["device"]["views"]
        self.assertEqual({k: v["library"] for k, v in views.items()}, LIBRARIES)
        self.assertEqual(len({v["model"] for v in views.values()}), 1)
        for view in views.values():
            cells = view["instances"]
            self.assertEqual(cells["tb"], 1)
            self.assertEqual(cells["EventMeter"], 1)
            self.assertEqual(cells[REGISTER["cell"]], 12)
            self.assertEqual(sum(cells.values()) - 2, 41)
