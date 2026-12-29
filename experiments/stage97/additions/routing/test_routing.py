"""Keep the archived scope, contracts, and costs consistent with the reference models."""
import json
import unittest

from .__main__ import ROOT, projects


class Routing(unittest.TestCase):
    def test_caller_contracts(self):
        folder = ROOT / "docs/measurements/stage-97/additions"
        first = json.loads((folder / "routing-initial.json").read_text())["cases"]
        actual = json.loads((folder / "routing.json").read_text())["cases"]
        expected = {}
        for case, counts, explicit, inject in projects():
            key = case.key + ("_explicit" if explicit else "")
            self.assertEqual(actual[key]["coverage"], counts)
            self.assertEqual(actual[key]["samples"], len(case.vectors))
            self.assertEqual(actual[key]["state"], case.state_bits)
            self.assertEqual(actual[key]["coverage"], first[key]["coverage"])
            self.assertEqual(set(actual[key]["cost"]), {"sv", "v", "rtlil", "gates"})
            if inject:
                for name, mismatch in actual[key]["faults"].items():
                    self.assertEqual(mismatch["mismatch"], first[key]["faults"][name]["mismatch"])
            if explicit:
                self.assertEqual(expected[case.key], case.vectors)
            else:
                expected[key] = case.vectors
            if case.name == "collector":
                for fmt, costs in actual[key]["cost"].items():
                    self.assertEqual(costs["flops"], case.params["N"] - 1)
                    self.assertLess(costs["combinational"], first[key]["cost"][fmt]["combinational"])
        self.assertEqual(expected["collector_N2_W8_P2"], expected["pair_W8"])
        self.assertEqual(set(actual), set(first))
