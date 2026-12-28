"""Failure controls using existing RC1 inputs, without timing or compiler runs."""
import unittest

from ..stage74 import report
from . import RC1, ROOT, read
from .check import history, map_controls, observations, reruns


class Checks(unittest.TestCase):
    def test_history(self):
        old = read(RC1)
        kits = dict(preview=old["baseline"], rc1=old["package"])
        receipt = read(ROOT/"stage75/rc.json")
        history(kits, receipt)
        kits["rc1"] = kits["preview"]
        with self.assertRaises(ValueError):
            history(kits, receipt)
        kits["rc1"] = old["package"]
        receipt["programs"]["orc"] = old["package"]["compiler"]
        with self.assertRaises(ValueError):
            history(kits, receipt)

    def test_observations(self):
        path = ROOT/"stage74/rc/runs.json.gz"
        first, other = read(path), read(path)
        observations(first, other)
        other["cases"]["r6c"]["fault"]["mark"] += "!"
        with self.assertRaises(ValueError):
            observations(first, other)

    def test_maps(self):
        cases = read(ROOT/"stage74/rc/support.json.gz")["maps"]["cases"]
        map_controls(cases)
        cases["whitespace"] = cases["canonical"]
        with self.assertRaises(ValueError):
            map_controls(cases)

    def test_reruns(self):
        root = ROOT/"stage74/rc"
        raw = read(root/"runs.json.gz")
        table = report.validate(raw)
        extra = read(root/"focus.json.gz")
        extra["cpu"] = 10
        self.assertIn("r6c.four_checked", reruns(raw, table, extra))
        extra["runs"]["r8"].pop()
        with self.assertRaises(ValueError):
            reruns(raw, table, extra)

    def test_additional_windows(self):
        from .review import HERE, audit, counter
        root = HERE/"diagnostics"
        self.assertEqual(audit(root), read(root/"summary.json"))
        row = read(root/"12/counter.json.gz")
        row["samples"].pop()
        with self.assertRaises(ValueError):
            counter(row, 12, row["input"], row["tools"])
