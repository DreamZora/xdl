"""Check scope, first-error, replay and state correspondence independently of installed tools."""
from copy import deepcopy
import json
import unittest

from . import HERE, seal
from .verify import audit


class Qualification(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((HERE/"results.json").read_bytes())

    def test_frozen_reference_and_all_profiles(self):
        self.assertEqual(self.report["seal"], seal())
        audit(self.report)

    def test_disclosed_run_is_not_independent(self):
        bad = deepcopy(self.report)
        bad["widths"]["32"]["independent"] = True
        with self.assertRaisesRegex(ValueError, "workload"):
            audit(bad)

    def test_identical_commands_do_not_advance_the_sequence(self):
        bad = deepcopy(self.report)
        bad["widths"]["73"]["stats"]["writes"] += 1
        with self.assertRaisesRegex(ValueError, "workload"):
            audit(bad)

    def test_wrong_write_enable_or_missing_pin_sample(self):
        for missing in ("pin", "enable"):
            with self.subTest(case=missing):
                bad = deepcopy(self.report)
                mapped = bad["widths"]["73"]["styles"]["candidate"]["hardware"]["gates"]
                if missing == "pin":
                    mapped["traces"]["abc"]["samples"] -= 1
                else:
                    mapped["cost"]["generic"]["write_enable_checks"][1] -= 1
                with self.assertRaisesRegex(ValueError, "hardware|enable"):
                    audit(bad)

    def test_first_word_and_repair_cannot_be_substituted(self):
        for case in ("word", "prefix", "repair"):
            with self.subTest(case=case):
                bad = deepcopy(self.report)
                style = bad["widths"]["73"]["styles"]["candidate"]
                if case == "word":
                    style["mutations"]["identical"]["sv"]["actual"] = "0"
                elif case == "prefix":
                    style["mutations"]["blocked"]["prefix"]["orc"] = "broken"
                else:
                    style["repaired"]["upper"]["trace"] = "broken"
                with self.assertRaisesRegex(ValueError, "first|prefix|recovery"):
                    audit(bad)
