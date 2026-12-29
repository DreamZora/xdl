"""Reject stale import/parameter state and evidence from the individual trials."""
from copy import deepcopy
import unittest

from ..stage74 import digest
from ..stage83legacy import read
from ..stage87cold import arguments, bindings
from ..stage87cold.report import SECOND, tools as individual
from ..stage87mixed.report import verify_controls
from .controls import review, verify_gaps
from .identity import tools
from .report import CONTROLS


class PostMerge(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = read(CONTROLS)

    def test_exact_receipt_and_peaks(self):
        self.assertEqual(digest(CONTROLS),
                         "f949dceb8ed74a06fd061e43da6a55725c35f9c420e8a5c5d0f274702ee2e1f8")
        result = review(self.data)
        self.assertEqual(result["risks"], [])
        self.assertEqual(result["decreases"], [])
        self.assertEqual(sum(map(len, result["points"].values())), 25)
        self.assertEqual(result["points"]["32768"]["swap"]["kib"]["fast"], 11824)
        self.assertEqual(len(self.data["missing"]), 7)
        self.assertEqual(len(self.data["controls"]["arguments"]), 20)

    def test_reject_program_swaps(self):
        with self.assertRaisesRegex(ValueError, "^program$"):
            arguments.verify(self.data["controls"])
        with self.assertRaisesRegex(ValueError, "^programs$"):
            bindings.review(self.data["memory"], SECOND)
        with self.assertRaisesRegex(ValueError, "wrong program"):
            verify_controls(dict(tools=tools()))
        with self.assertRaisesRegex(ValueError, "wrong program"):
            verify_controls(dict(tools=individual(SECOND)), expected_tools=tools())

    def test_reject_acceptance_and_stale_response(self):
        for i, other in ((1, 0), (3, 1), (5, 3), (6, 0)):
            wrong = deepcopy(self.data["missing"])
            wrong[i]["response"] = wrong[other]["response"]
            with self.subTest(position=i), self.assertRaises(ValueError):
                verify_gaps(wrong, self.data["controls"])
