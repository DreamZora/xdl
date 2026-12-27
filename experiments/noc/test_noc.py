"""Rebuild the independent trace and fault positions without compilers or EDA tools."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import unittest

from . import DESIGN, FAULTS, GRAPH, TARGETS
from .oracle import rows, audit


class RouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.trace = rows()
        cls.results = json.loads(Path(__file__).with_name("results.json").read_bytes())

    def test_contention_and_three_simultaneous_outputs(self):
        after = [r["after"] for r in self.trace[:7]]
        self.assertEqual(self.trace[1]["before"]["taken"], 5)
        self.assertEqual(after[1]["taken"], 2)
        self.assertEqual([x["present"] for x in after], [0, 0, 0, 4, 7, 1, 0])
        self.assertEqual([after[4]["item"+str(i)] for i in range(3)], [0x122, 0x411, 0xa33])
        self.assertEqual(after[5]["item0"], 0x044)

    def test_ledger_and_full_reset(self):
        seen = audit(self.trace)
        self.assertEqual(seen, self.results["coverage"])
        self.assertEqual(seen, self.results["cases"]["base"]["observed"])
        self.assertEqual(seen["canceled"], 6)
        self.assertEqual(sum(seen["routes"].values()), 223)
        self.assertEqual(len(seen["routes"]), 9)
        self.assertEqual(self.results["trace"], sha256(json.dumps(self.trace, sort_keys=True).encode()).hexdigest())

    def test_reject_stall_route_and_loss(self):
        for index, pin, replacement, message in (
            (5, "item2", 0, "stalled exit"),
            (5, "item0", 0x411, "wrong or repeated delivery"),
            (-2, "present", 0, "missing drain"),
        ):
            trace = deepcopy(self.trace)
            trace[index]["before"][pin] = replacement
            with self.subTest(pin=pin), self.assertRaisesRegex(ValueError, message):
                audit(trace)

    def test_real_edits_and_coverage(self):
        cases = self.results["cases"]
        self.assertEqual(set(cases), {"base", *FAULTS})
        self.assertEqual(set(self.results["rejections"]), {"E_RESET", "E_COMB_LOOP"})
        for key, result in cases.items():
            self.assertEqual(set(result["hardware"]), set(TARGETS))
            sources = {module + ".xdl": (DESIGN/(module + ".xdl")).read_text() for module in GRAPH}
            if key == "base":
                self.assertEqual(result["mapping"]["state_bits"], 80)
                self.assertEqual({h["flops"] for h in result["hardware"].values()}, {80})
            else:
                module, old, new, first = FAULTS[key]
                file = module + ".xdl"
                self.assertEqual(result["first"], list(first))
                self.assertEqual(self.trace[first[0]-1][first[1]][first[2]], first[3])
                self.assertIn(old, sources[file].splitlines()[result["line"]-1])
                self.assertEqual(sources[file].count(old), 1)
                sources[file] = sources[file].replace(old, new)
            self.assertEqual(result["sources"], {k: sha256(v.encode()).hexdigest() for k, v in sources.items()})
