from hashlib import sha256
import json
from pathlib import Path
import unittest

from ..round3.allocator import FAULTS
from .generate import allocator, bank, tree


class EvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads(Path(__file__).with_name("results.json").read_bytes())

    def test_allocator(self):
        r = self.report["allocator"]
        self.assertEqual(r["source"], sha256(allocator().render().encode()).hexdigest())
        self.assertEqual(r["samples"], 2062)
        self.assertEqual(set(r["cases"]), {"base", *FAULTS})
        self.assertIn("E_RAM", r["duplicate"])
        for key, case in r["cases"].items():
            self.assertEqual(set(case["hardware"]), {"sv", "v", "rtlil", "gates"})
            for t, cost in case["hardware"].items():
                self.assertEqual(cost["mapped_flops"], 47)
                self.assertEqual(cost["raw_read_ports"], 0 if t == "gates" else 2)
                self.assertEqual(cost["raw_write_ports"], 0 if t == "gates" else 2)
            event = case["events"]["bits"]
            if key in FAULTS:
                self.assertEqual((event["sample"], event["phase"], event["pin"]), FAULTS[key][2][:3])
            else:
                self.assertIsNone(event)
            self.assertEqual(case["events"]["plain"] is None, key in ("base", "lost_bit"))

    def test_irq(self):
        for n in (1, 3):
            normal = self.report["irq"][str(n)]["normal"]
            graph = normal["mapping"]
            self.assertEqual((graph["children"], graph["state_bits"]), (33 * n, 64 * n))
            self.assertEqual(self.report["irq"][str(n)]["events"]["distinct_winners"], 32 * n)
            for unit, source in (("IrqBank", bank()), ("IrqTree", tree(n))):
                self.assertEqual(graph["sources"][unit + ".xdl"], sha256(source.render().encode()).hexdigest())
        faults = self.report["irq"]["3"]["faults"]
        self.assertEqual(faults["swap_groups"]["first_difference"], [2, "after", "pending", 1 << 31, 0])
        self.assertEqual(faults["swap_lanes"]["first_difference"], [10, "after", "pending", 0xaaaaaaaa, 0xb2aaaaaa])
        history = self.report["walk"]
        self.assertEqual([s["groups"] for s in history], [30, 31, 32, 31, 30])
        self.assertEqual(sum(s["samples"] for s in history), 7199)
        self.assertTrue(all(s["rebuilt"] == ["IrqTree"] for s in history[1:]))
        self.assertEqual(len({s["response_sha256"] for s in history}), 3)

    def test_cost_and_parameters(self):
        cols = self.report["columns"]
        for target in ("sv", "v", "rtlil", "gates"):
            for mode, count in (("static", 0), ("dynamic", 35)):
                stats = cols[mode]["hardware"][target]
                self.assertEqual(stats["flops"], 10)
                self.assertEqual(stats["cells"] - stats["flops"], count)
        chain = self.report["original_chain"]
        self.assertEqual(chain["definitions"], ["Chain", "Elastic$W$8"])
        self.assertEqual(len(chain["instances"]), 3)
        for message, code in zip(chain["diagnostics"], ("E_COMB_LOOP", "E_CONST", "E_CONSTRAINT"), strict=True):
            self.assertIn(code, message)
