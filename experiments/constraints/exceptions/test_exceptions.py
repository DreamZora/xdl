"""Offline checks of preflight, archive coverage and adversarial reports."""
from copy import deepcopy
import csv
from decimal import Decimal as D
from hashlib import sha256
import json
import tomllib
import unittest

from ...holdout import recorded
from ...stage10 import ROOT
from . import HERE, MODES, REVIEW, TARGET, approve, bind, inputs
from .audit import decode, readback
from .engine import FAULTS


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


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((HERE/"results.json").read_text())
        cls.examples = {}
        for section in (HERE/"examples.txt").read_text().split("SCENE ")[1:]:
            name, *paths = section.split("CHECK ")
            for path in paths:
                label, block = path.split("\n", 1)
                start, end, mode = label.split()
                cls.examples[name.strip(), mode] = (block, start, end, mode)
        with (HERE/"paths.tsv").open() as handle:
            cls.rows = list(csv.DictReader(handle, delimiter="\t"))

    def test_integrity_and_scope(self):
        for file, key in ((REVIEW, "review"), (MODES, "modes"),
                          (HERE/"paths.tsv", "paths"), (HERE/"examples.txt", "examples")):
            self.assertEqual(sha256(recorded(file)).hexdigest(), self.report[key])
        keys = {(r["format"], r["corner"], r["scene"]) for r in self.rows}
        self.assertEqual(len(keys), 102)
        self.assertEqual(len(keys), len(self.rows))
        self.assertEqual(self.report["observed"], sum(int(r["observed"]) for r in self.rows))
        self.assertEqual(self.report["checked"], 82*len(keys))
        for fmt, record in self.report["formats"].items():
            self.assertEqual(set(record["budget_violations"]), set(self.report["liberty"]))
            for corner in self.report["liberty"]:
                self.assertEqual({name for f, c, name in keys if (f, c) == (fmt, corner)},
                                 {"base", "static", "multi", "uncertainty", "budget", *FAULTS})
            for label, info in self.report["scenes"].items():
                self.assertEqual(info["changed_sdc"], label in FAULTS)
                if label in FAULTS:
                    self.assertNotEqual(record["readback"][label], record["readback"][info["review"]])
        self.assertEqual(self.report["scenes"]["flip_ref"]["wrong_effect"], 0)
        self.assertEqual(self.report["scenes"]["swapped"]["wrong_effect"], 82)
        self.assertEqual(self.report["scenes"]["missing_margin"]["wrong_effect"], 41)
        self.assertEqual(len(self.report["scenes"]["cut_group"]["missing"]), 7)

    def test_target_measurements(self):
        table = {(r["format"], r["corner"], r["scene"]): r for r in self.rows}
        for (fmt, corner, label), row in table.items():
            base = table[fmt, corner, "base"]
            if label == "budget":
                self.assertEqual(D(row["max_bound_ns"]), D("0.55"))
                self.assertEqual(D(row["min_bound_ns"]), D("0.20"))
                self.assertLess(D(row["max_slack_ns"]), 0)
            if label == "masked_budget":
                self.assertEqual(row["max_slack_ns"], "missing")
                self.assertEqual(int(row["violation_count"]), 0)
                self.assertEqual(row["min_slack_ns"], table[fmt, corner, "budget"]["min_slack_ns"])
            if label in ("static", "wrong_launch", "wrong_capture"):
                self.assertEqual(row["observed"], "81")
                self.assertEqual(row["max_slack_ns"] == "missing", label == "static")
            if label == "multi":
                self.assertEqual(D(row["max_capture_ns"]), 30)
                self.assertEqual(row["min_slack_ns"], base["min_slack_ns"])
                flipped = table[fmt, corner, "flip_ref"]
                for pin in ("min_slack_ns", "max_slack_ns", "min_capture_ns", "max_capture_ns"):
                    self.assertEqual(row[pin], flipped[pin])
            if label == "no_hold":
                self.assertEqual(D(row["min_capture_ns"]), 20)
                self.assertLess(D(row["min_slack_ns"]), 0)

    def test_reported_slacks_match_excerpts(self):
        for (scene, mode), args in self.examples.items():
            row, = [r for r in self.rows if r["format"] == "v" and r["corner"].startswith("typ_")
                    and r["scene"] == scene]
            if args[0].strip() == "MISSING":
                self.assertEqual(row[mode+"_slack_ns"], "missing")
            else:
                self.assertEqual(decode(*args).slack, D(row[mode+"_slack_ns"]))

    def test_reject_damaged_reports(self):
        for scene, mode, old, new in (
            ("budget", "max", "max_delay", "min_delay"),
            ("budget", "max", "0.550000", "0.650000"),
            ("budget", "max", "VIOLATED", "MET"),
            ("uncertainty", "max", "-0.200000", "0.200000"),
            ("multi", "max", "30.000000", "10.000000"),
            ("base", "min", "rise edge", "fall edge"),
            ("base", "min", "OBSERVED g33/Q", "OBSERVED g37/Q"),
            ("base", "min", "library hold time", "library setup time"),
        ):
            block, *args = self.examples[scene, mode]
            self.assertIn(old, block)
            with self.subTest(scene=scene, mode=mode, old=old), self.assertRaises(ValueError):
                decode(block.replace(old, new), *args)
        for log in ("INPUT old\nEND 82\n", "INPUT current\n", "INPUT current\nError: STA\nEND 82\n"):
            with self.assertRaisesRegex(ValueError, "E_STALE"):
                readback(log, "current", {})
