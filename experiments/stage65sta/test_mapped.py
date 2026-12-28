import json
import unittest

from ..stage57sta.reference import CORNERS
from ..stage65flow import DUT
from .paths import fence, verify
from .timing import HERE


class MappedReplay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.timing = json.loads((HERE/"timing.json").read_bytes())
        cls.flow = json.loads((HERE.parent/"stage65flow/results.json").read_bytes())
        cls.result = json.loads((HERE/"mapped.json").read_bytes())
        _, cls.cells, cls.links = verify(cls.timing["resources"])

    def test_binding(self):
        self.assertEqual(self.result["links"], self.links)
        self.assertEqual(self.result["corners"], list(CORNERS))
        for name, digest, size, edges in (("restart", "vectors_sha256", 33132, (4235, 3845)),
                                         ("legacy", "legacy_sha256", 13052, (1230, 1039))):
            r = self.result["streams"][name]
            self.assertEqual(r["inputs"]["netlist"], self.timing["files"]["cells.json"])
            self.assertEqual(r["inputs"]["vectors"], self.flow[digest])
            self.assertEqual(r["tools"]["yosys"], self.timing["tools"]["yosys"]["sha256"])
            self.assertEqual((r["checked"], r["warmup"], r["outputs"]), (size, 0, DUT.outputs))
            self.assertEqual((r["status"], r["timing"], r["binding"]), ("passed", "not_run", "checked"))
            self.assertEqual(r["pins"], dict(status="passed", checked=36, mismatches=[]))
            self.assertEqual(r["clocks"], {s+"_clk": dict(edge="rising", checked=n)
                                           for s, n in zip(("tx", "rx"), edges)})
            self.assertEqual(r["model"], self.result["streams"]["restart"]["model"])

    def test_pin_and_trace_faults(self):
        ref = self.result["streams"]["restart"]["inputs"]
        self.assertEqual(self.result["rejected"], "receipt does not match artifacts")
        for name, first, port, errors in (("clock", 2, "ready", 4), ("swap", 86, "rx_busy", 31811),
                                          ("drop", 3114, "ready", 4501)):
            r = self.result["mutations"][name]
            self.assertNotEqual(r["inputs"]["netlist"], ref["netlist"])
            self.assertEqual(r["inputs"]["vectors"], ref["vectors"])
            self.assertEqual(r["inputs"]["contract"], ref["contract"])
            self.assertEqual((r["first"]["event"], r["first"]["port"], r["mismatches"]), (first, port, errors))
            self.assertNotEqual(r["first"]["expected"], r["first"]["actual"])
            wrong = [["tx_clk", self.cells[fence("tx")[1]]+".CLK"]] if name == "clock" else []
            self.assertEqual(r["pins"]["mismatches"], wrong)
        self.assertEqual(self.result["mutations"]["drop"]["mismatches"], self.flow["cases"]["lose_retry"]["errors"])
