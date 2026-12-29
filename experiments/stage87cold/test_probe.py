"""Guard first-use semantics and both generations of binary identities."""
from collections import Counter
import json
from itertools import permutations
import unittest

from ..stage83legacy import read
from ..stage87mixed import CASES, fixture
from ..stage87mixed.__main__ import TOOLS, collect
from ..stage87mixed.recheck import FOLDER
from ..stage87mixed.report import verify_controls
from . import HERE
from .probe import LABELS, ROUTES, steps, summarize
from .report import check_pair, tools


class Probe(unittest.TestCase):
    def test_live_source_and_first_simulation(self):
        case = fixture("mixed")
        first = [(req, json.loads(reply)) for _, req, reply in steps(case, "direct")]
        after = [(req, json.loads(reply)) for _, req, reply in steps(case, "after_source")]
        self.assertNotIn("trace", after[0][1])
        self.assertEqual(first[0][0], after[1][0])
        self.assertEqual(first[0][1]["trace"], after[1][1]["trace"])
        self.assertFalse(after[1][1]["plan_reused"])
        self.assertFalse(first[0][1]["plan_reused"])
        self.assertEqual(first[0][1]["rebuilt"], case.definitions)
        self.assertEqual(after[1][1]["reused"], case.definitions)
        self.assertEqual(after[2], first[1])
        self.assertTrue(first[1][1]["plan_reused"])

    def test_all_phases_both_routes(self):
        data = read(HERE / "probe.json.gz")
        result = summarize(data)
        self.assertEqual((result["processes"], result["requests"]), (1800, 4500))
        for name in CASES:
            for route in ROUTES:
                labels = [r["label"] for r in data["samples"]
                          if r["case"] == name and r["route"] == route]
                orders = Counter(zip(*[iter(labels)]*3))
                self.assertEqual(orders, dict.fromkeys(permutations(LABELS.values()), 10))

    def test_old_audit_rejects_new_binary_and_vice_versa(self):
        trial = tools()
        self.assertNotEqual(TOOLS["fast"], trial["fast"])
        self.assertEqual(TOOLS | {"fast": trial["fast"]}, trial)
        for got, wanted in [(trial, {}), (TOOLS, {"expected_tools": trial})]:
            with self.assertRaisesRegex(ValueError, "wrong program"):
                verify_controls({"tools": got}, **wanted)
        with self.assertRaisesRegex(ValueError, "changed program"):
            collect({}, None)

    def test_reject_wrong_generation_load_and_order(self):
        old = read(FOLDER / "samples.json.gz")
        end = old["intervals"]["12"]["end_ns"]
        gate = dict(time_ns=end+1, load1=0)
        new = dict(old, tools=tools(), intervals={"10": {"start_ns": end+2}})
        check_pair(gate, old, new)
        for bad in (dict(gate, load1=12), dict(gate, time_ns=end), dict(gate, time_ns=end+2)):
            with self.assertRaisesRegex(ValueError, "precondition"):
                check_pair(bad, old, new)
        for k in ("inputs", "controls", "timed", "tools"):
            with self.subTest(key=k), self.assertRaises(ValueError):
                check_pair(gate, old, new | {k: {}})
