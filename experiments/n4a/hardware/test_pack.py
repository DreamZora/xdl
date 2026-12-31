"""Offline negative tests for the single-bit gate proof obligation."""
from copy import deepcopy
import unittest

from .pack import guarded, pack, verify
from .structure import instances, memory_map


class Repack(unittest.TestCase):
    def setUp(self):
        self.unit = dict(
            ports=dict(clk=dict(direction="input", bits=[2]), q=dict(direction="output", bits=[3, 4])),
            netnames=dict(g0=dict(bits=[3, 4], attributes=dict(init="01"))),
            cells={f"u{q}": dict(type="$_DFFE_PP_", connections=dict(
                C=[2], E=["1"], Q=[q], D=[7-q])) for q in (3, 4)})
        self.grouped = pack(self.unit)

    def test_single_control(self):
        self.assertEqual(verify(self.unit, self.grouped, self.unit),
                         dict(primitives=2, groups=1, initialized_bits=2))
        self.unit["cells"]["u4"]["connections"]["E"] = ["0"]
        self.assertEqual(len(pack(self.unit)["cells"]), 2)

    def test_independent_enables(self):
        self.unit["netnames"]["g0"]["attributes"]["init"] = "00"
        self.unit["cells"]["u4"]["connections"]["E"] = ["0"]
        modules = {}
        grouped = pack(self.unit, modules)
        cell, = grouped["cells"].values()
        self.assertEqual(cell["connections"]["E"], ["1", "0"])
        model = modules[cell["type"]]
        self.assertEqual(model["netnames"]["Q"]["attributes"]["init"], "00")
        self.assertEqual([v["connections"]["E"][0] for v in model["cells"].values()],
                         model["ports"]["E"]["bits"])

    def test_changed_graph(self):
        for path, replacement in (
            (("cells", "u3", "connections", "D"), [3]),
            (("netnames", "g0", "attributes", "init"), "00"),
            (("ports", "q", "bits"), [4, 3]),
            (("ports", "q", "bits"), [4, 4]),
            (("cells", "u4", "type"), "$_DFFE_PN_"),
        ):
            restored = deepcopy(self.unit)
            item = restored
            for name in path[:-1]:
                item = item[name]
            item[path[-1]] = replacement
            with self.assertRaises(ValueError):
                verify(self.unit, self.grouped, restored)

    def test_guard(self):
        source = ("module XumiDffe2_x(C, D, E, Q);\n"
                  "  always @(posedge C)\n    if (E[1]) Q[1] <= D[1];\n"
                  "  always @(posedge C)\n    if (E[0]) Q[0] <= D[0];\nendmodule")
        result = guarded(source)
        self.assertEqual(result.count("always @(posedge C) if (|E) begin"), 1)
        self.assertIn("if (E[1]) Q[1] <= D[1];", result)
        self.assertIn("if (E[0]) Q[0] <= D[0];", result)
        for old, new in (("D[1]", "D[0]"), ("E[1]", "E[0]"), ("posedge", "negedge"),
                         ("<=", "="), ("2_x", "3_x")):
            with self.assertRaises(ValueError):
                guarded(source.replace(old, new, 1))

    def test_copies(self):
        graph = {"Top": {"a": "Leaf", "b": "Leaf"}, "Leaf": {}}
        self.assertEqual(instances(graph, "Top"), {"Top": "Top", "Top.a": "Leaf", "Top.b": "Leaf"})
        graph["Leaf"]["c"] = "Top"
        with self.assertRaisesRegex(ValueError, "invalid module"):
            instances(graph, "Top")

    def test_image_order_and_ports(self):
        p = dict(MEMID="rom", SIZE="10", WIDTH="1000", ABITS="1", OFFSET="0", RD_PORTS="1",
                 WR_PORTS="0", RD_CLK_ENABLE="0", INIT="0011010000010010")
        module = dict(cells=dict(u=dict(type="$mem_v2", parameters=p)))
        spec = dict(rom=(2, 8))
        self.assertEqual(memory_map(module, spec, True, bytes.fromhex("1234"))["rom"]["writes"], 0)
        with self.assertRaisesRegex(ValueError, "initialization"):
            memory_map(module, spec, True, bytes.fromhex("3412"))
        p["RD_PORTS"] = "10"
        with self.assertRaisesRegex(ValueError, "RD_PORTS"):
            memory_map(module, spec, True, bytes.fromhex("1234"))
