"""Current and historical runs use the same stimuli but different hardware evidence."""
from copy import deepcopy
import unittest

from ..stage42four import vectors
from ..stage42four.__main__ import summarize
from . import archive, current, errors


class Development(unittest.TestCase):
    def test_separate_reports_and_the_same_read_enable_counterexample(self):
        old = archive.reference("stage71")["suites"]["errors"]
        new = errors.expected(current)
        self.assertEqual(new["ram"], old["ram"])
        self.assertEqual(new["F39"], old["F39"])
        self.assertEqual({k for k in old["reports"] if old["reports"][k] != new["reports"][k]},
                         {"42four", "60ram"})
        self.assertEqual(len(new["F31"]["default"]), 8)
        for name, row in new["F31"]["default"].items():
            for key in ("step", "entry", "cycles", "first"):
                self.assertEqual(row[key], old["F31"]["default"][name][key])
        for candidate, baseline in ((old, current), (new, archive.reference)):
            with self.assertRaisesRegex(ValueError, "evidence changed"):
                errors.validate(candidate, baseline)

    def test_data_z_does_not_replace_the_enable_witness(self):
        _, raw, ff = vectors("rising", "whole", 3)
        held = raw["data-z"]
        self.assertEqual(held[44:68], "x0x1" * 6)
        changed = {"data-z": held[:44] + "z0z1" * 6 + held[68:]}
        rows = [raw, {**raw, **changed}, {**ff, **changed}]
        events = [dict(step=step, snapshot=i, before=str(i))
                  for i, step in enumerate(("OPT_EXPR", "OPT_DFF", "NEXT"))]

        def check(samples):
            return summarize(samples, events, raw, ff, "default", [{}], forwarded_z_depth=3)

        self.assertEqual([t["step"] for t in check(rows)], ["OPT_EXPR", "OPT_DFF"])
        for index, probe in ((1, "data-z"), (2, "re-x"), (2, "re-z")):
            broken = deepcopy(rows)
            broken[index][probe] = raw[probe]
            with self.assertRaises(ValueError):
                check(broken)
