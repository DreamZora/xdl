"""Offline checks of preflight, archive coverage and adversarial reports."""
from copy import deepcopy
import json
import tomllib
import unittest

from ...stage10 import ROOT
from . import REVIEW, TARGET, approve, bind, inputs


class Preflight(unittest.TestCase):
    def setUp(self):
        path = ROOT / "experiments/stage10/evidence/v/mapping.json"
        self.aliases = json.loads(path.read_text())["aliases"]
        self.review = tomllib.loads(REVIEW.read_text())

    def test_scopes(self):
        current = inputs(self.aliases)
        self.assertEqual(len(current), 4)
        self.assertIn("-setup -end 3", current["multi"]["commands"][0])
        self.assertIn("-hold -start 2", current["multi"]["commands"][1])
        self.assertEqual(current["static"]["commands"],
                         ["set_false_path -setup " + bind(self.aliases, TARGET)])

    def test_scope_and_pair_rejections(self):
        for name, edits in (
            ("static", dict(reason=" ")), ("static", dict(mode="stream")),
            ("static", dict(launch="right[0]")), ("static", dict(through="*")),
            ("budget", dict(launch="total[4]", capture="left[0]")),
            ("budget", dict(min_ps=None)), ("budget", dict(min_ps=200.0)),
            ("multi", dict(hold_cycles=1)), ("multi", dict(hold_ref="end")),
            ("uncertainty", dict(clock="[all_clocks]")), ("uncertainty", dict(hold_ps=0)),
        ):
            with self.subTest(name=name, edits=edits), self.assertRaisesRegex(ValueError, "E_"):
                approve(name, self.review[name] | edits, self.aliases, "same_rising")
        for relation in ("unknown", "asynchronous", "generated", "falling"):
            with self.assertRaisesRegex(ValueError, "E_UNSUPPORTED"):
                approve("multi", self.review["multi"], self.aliases, relation)

    def test_bad_pin_role_and_ambiguity(self):
        with self.assertRaisesRegex(ValueError, "E_SCOPE"):
            bind(self.aliases, TARGET[::-1])
        with self.assertRaisesRegex(ValueError, "E_SCOPE"):
            bind(self.aliases, ("left[3]", "total[1]"))
        changed = deepcopy(self.aliases)
        changed[TARGET[1]]["capture"] = changed[TARGET[1]]["launch"]
        with self.assertRaisesRegex(ValueError, "E_BIND"):
            bind(changed, TARGET)
        self.aliases["other"] = self.aliases[TARGET[0]]
        with self.assertRaisesRegex(ValueError, "E_BIND"):
            bind(self.aliases, TARGET)
