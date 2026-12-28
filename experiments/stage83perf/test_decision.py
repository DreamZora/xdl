"""Bind the control programs, require both windows in each independent run."""
from copy import deepcopy
from unittest import TestCase

from ..stage82delivery import read
from ..stage83edge.test_results import BASE, TRIAL
from . import HERE
from .decision import decision, verify


class Decision(TestCase):
    def test_series(self):
        self.assertEqual(verify(HERE)["binaries"], [BASE, TRIAL])

    def test_cannot_override_first_cpu_or_other_project(self):
        pair = [read(HERE/name/"summary.json") for name in ("primary", "focus")]
        for name, metric in (("r6c", "wall"), ("n4b", "cpu_ns"), ("n4b", "rss")):
            main, focus = deepcopy(pair)
            main["stop"].append([name, "delivery", metric])
            with self.assertRaisesRegex(ValueError, "initial failure"):
                decision(main, focus)
        main, focus = deepcopy(pair)
        focus["source"] = "0"*64
        with self.assertRaisesRegex(ValueError, "different builds"):
            decision(main, focus)

    def test_missing_project_requires_explicit_focus(self):
        from .report import collect
        with self.assertRaisesRegex(ValueError, "missing workload"):
            collect(HERE/"focus")
