"""Check both diagnostic archives independently of any installed compiler."""
from copy import deepcopy
from itertools import product
import json
import unittest

from .__main__ import cases, check, FORMATS, GOOD, HERE


class Evidence(unittest.TestCase):
    def setUp(self):
        self.before = json.loads((HERE/"before.json").read_bytes())
        self.after = json.loads((HERE/"after.json").read_bytes())

    def test_unchanged_exports_and_exact_diagnostics(self):
        check(self.after, self.before)
        self.assertNotEqual(self.before["compiler"], self.after["compiler"])
        self.assertEqual(set(self.before["outputs"]), {"/".join(k) for k in product(GOOD, FORMATS)})
        self.assertEqual({row[0] for row in cases()}, set(self.after["cases"]))
        self.assertEqual({key for key, row in self.before["cases"].items() if row.get("accepted")},
                         {"cr", "nel", "ls", "ps"})
        for name in ("lf", "crlf"):
            self.assertEqual(self.before["cases"][name], self.after["cases"][name])
        self.assertEqual(self.before["cases"]["missing"]["column"], 8)
        self.assertEqual(self.after["cases"]["missing"]["column"], 2)

    def test_missing_output_spurious_success_and_shifted_error_fail(self):
        for change in ("netlist", "accept", "column"):
            after = deepcopy(self.after)
            if change == "netlist":
                del after["outputs"][GOOD[0]+"/gates"]
            elif change == "accept":
                after["cases"]["ls"] = self.before["cases"]["ls"]
            else:
                after["cases"]["reg"]["column"] += 1
            with self.assertRaises(ValueError):
                check(after, self.before)
