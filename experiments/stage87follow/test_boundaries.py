"""Check the new binary against the previous inputs without pooling windows."""
import unittest

from ..stage83legacy import read
from ..stage87paired import HERE as PREVIOUS, controls as old_controls, identity
from ..stage87mixed.report import verify_controls
from . import CONTROLS
from .report import controls, tools


class Boundaries(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archive = read(CONTROLS)

    def test_both_versions_reject_the_other_program(self):
        with self.assertRaisesRegex(ValueError, "^program$"):
            old_controls.review(self.archive)
        with self.assertRaisesRegex(ValueError, "^program$"):
            controls(read(PREVIOUS / "controls.json.gz"))
        with self.assertRaisesRegex(ValueError, "wrong program"):
            verify_controls(dict(tools=identity.tools()), expected_tools=tools())

    def test_retained_controls(self):
        summary = controls(self.archive)
        self.assertEqual(sum(map(len, summary["points"].values())), 25)
        self.assertEqual(summary["risks"], [])
        self.assertEqual(len(self.archive["memory"]["samples"]), 45)
        self.assertEqual(len(self.archive["controls"]["arguments"]), 20)
        self.assertEqual(len(self.archive["missing"]), 7)

    def test_large_map_swap_cannot_be_removed(self):
        samples = self.archive["memory"]["samples"]
        changed = dict(samples[-1]["measures"])
        del changed["swap"]
        items = [*samples[:-1], dict(samples[-1], measures=changed)]
        bad = self.archive | {"memory": self.archive["memory"] | {"samples": items}}
        with self.assertRaisesRegex(ValueError, "missing build"):
            controls(bad)
