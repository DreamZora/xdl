"""Keep the shape experiments and their independent evidence in sync."""

import json
import unittest

from . import HERE, cases
from .controls import MANUAL, sources
from .edits import endpoints
from .runner import FORMATS


class Shapes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = HERE.parents[1] / "docs/measurements/stage-96"
        cls.results = json.loads((folder / "results.json").read_text())
        cls.masks = json.loads((folder / "one-hot.json").read_text())

    def test_dimensions_and_traffic(self):
        table = self.results["topologies"]
        seen = set()
        for case, counts in cases():
            self.assertNotIn(case.key, seen)
            seen.add(case.key)
            row = table[case.key]
            self.assertEqual(row["samples"], len(case.vectors))
            self.assertEqual(row["traffic"], counts)
            designs = {"native", "external"}
            if case.params == MANUAL[case.name]:
                designs.add("manual")
            if counts:
                designs.update(("direct", "function", "grouped"))
                self.assertEqual(counts["accepted"], counts["delivered"] +
                                 counts["reset"] + counts["flushed"])
            self.assertEqual(set(row["designs"]), designs)
            for metrics in row["designs"].values():
                self.assertEqual(set(metrics["hardware"]), set(FORMATS))
                for area in metrics["hardware"].values():
                    self.assertEqual(area["flops"], case.state_bits)
        self.assertEqual(seen, set(table))

    def test_no_extra_selection_masks(self):
        table = self.results["topologies"]
        self.assertEqual(set(self.masks), {k for k in table if k.startswith("crossbar_")})
        for key, first in self.masks.items():
            designs = table[key]["designs"]
            current = designs["native"]["hardware"]
            self.assertEqual(current, designs["external"]["hardware"])
            for fmt, prior in first["hardware"].items():
                self.assertLessEqual(current[fmt]["combinational"], prior["combinational"])
        full = sources("crossbar", dict(N=4, M=3, W=5, L=2, K=2))["crossbar.xum"]
        self.assertNotIn("< 4", full)
        with self.assertRaisesRegex(ValueError, "K >="):
            sources("crossbar", dict(N=5, M=3, W=5, L=2, K=2))

    def test_endpoint_coverage_and_first_differences(self):
        report = self.results["edits"]["pipeline"]
        wiring = report["wiring"]
        for name in ("as_written", "named_order"):
            self.assertEqual(wiring[name]["endpoints"], len(endpoints(3, 8)["checks"]))
        for change, mutation in (("swapped", "same_width"), ("neighbor", "wrong_stop")):
            self.assertEqual(wiring[change]["event"], report[mutation]["event"])
            self.assertIn("pipeline.u[0]", wiring[change]["rejected"])
        self.assertEqual(report["record_order"]["code"], "E_TYPE")
        self.assertEqual(report["cdc"]["code"], "E_CDC")
