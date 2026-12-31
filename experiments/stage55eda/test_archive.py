"""Audit evidence against the package bytes and independent control expectations."""
import json
from pathlib import Path
import tempfile
import tomllib
import unittest

from . import HERE, fixtures, xc7
from ..example_history import ROOT
from ..stage54bind.trials import digest


class Evidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((HERE / "results.json").read_bytes())
        cls.cases = cls.report["cases"]

    def test_inputs_and_execution(self):
        self.assertRegex(self.report["tools"]["compiler"], r"^[a-f0-9]{64}$")
        with tempfile.TemporaryDirectory() as temp:
            paths = fixtures(Path(temp), Path("cells_sim.v"), Path("cells_sim.v"),
                             loom_package=ROOT / "examples/stage54local/loom")
            self.assertEqual(paths.keys(), self.cases.keys())
            for name, case in paths.items():
                with self.subTest(case=name):
                    result = self.cases[name]
                    self.assertEqual(result["top_sha256"], digest(case.top))
                    self.assertEqual((result["top"], result["device"]), (case.top.stem, case.device))
                    self.assertEqual(result["compared"], ["python-v", "native-v", "native-sv"])
                    count = len(case.vectors()[0])
                    self.assertEqual(result["simulation"],
                                     dict(checked=count, engine="interpreter", samples=count, status="ok"))
                    self.assertEqual(result["physical"]["netlist"], result["physical"]["rtl"])
                    packages, models = {}, set()
                    for package in case.packages:
                        manifest = tomllib.loads((package / "package.toml").read_text())
                        files = ["package.toml", *manifest.get("files", {}).values()]
                        packages[manifest["name"]] = {path: digest(package / path) for path in files}
                        for binding in manifest["bindings"].values():
                            if binding["device"] == case.device:
                                if "model" in binding:
                                    models.add(digest(package / manifest["files"][binding["model"]]))
                                else:
                                    models.add(binding["model_sha256"])
                    self.assertEqual(result["packages"], packages)
                    self.assertEqual(set(result["models"].values()), models)

    def test_two_registers_and_reset_priority(self):
        for name in ("local", "ice", "direct"):
            result = self.cases[name]
            owner = "local.cells" if name == "local" else "ice40.register"
            self.assertEqual(result["bindings"], {
                "Bank.left.stage": owner + ".reg", "Bank.right.stage": owner + ".reg",
                "Bank.choose": owner + ".gate"})
            for lane in ("l", "r"):
                correct = dict(matched=16, mismatches=[])
                self.assertEqual(result["logical"][lane], correct)
                expected = dict(matched=14, mismatches=[12, 13]) if name == "direct" else correct
                self.assertEqual(result["physical"]["rtl"][lane], expected)
            if name != "local":
                self.assertEqual(result["physical"]["pins"],
                                 dict(SB_DFFESR=2, SB_CARRY=10, SB_LUT4=219 if name == "direct" else 221))

    def test_crossed_data(self):
        for name in ("loom", "crossed"):
            result = self.cases[name]
            self.assertEqual(result["bindings"], {"Braid.weave": "loom.local.weave"})
            self.assertEqual(result["logical"], dict(samples=512, mismatches=0, first=[]))
            physical = result["physical"]
            self.assertEqual(physical["pins"], dict(cell="LaneSwitch", gates={"$_MUX_": 8}, pin_bits=17))
            self.assertEqual(physical["rtl"]["mismatches"], 512 - 2 * 16 if name == "crossed" else 0)
        self.assertEqual(self.cases["crossed"]["physical"]["rtl"]["first"],
                         [dict(a=1, b=0, swap=0, expected=1, actual=2)])

    def test_equal_function_but_miswired_pins(self):
        for name, order in (("xc7", range(6)), ("double", (0, 2, 1, 3, 5, 4))):
            result = self.cases[name]
            self.assertEqual(result["bindings"], {"StatusMux.pick": "xilinx.xc7.mux"})
            self.assertEqual(result["logical"], dict(samples=64, mismatches=0))
            self.assertEqual(result["logical"], result["physical"]["rtl"])
            self.assertEqual(result["physical"]["pins"],
                             dict(cell="LUT6", init=xc7.TRUTH[::-1], pins=[xc7.PINS[i] for i in order],
                                  misplaced=[1, 2, 4, 5] if name == "double" else []))

    def test_wrong_edge_does_not_change_logical_model(self):
        clocks = self.report["clocks"]
        self.assertNotEqual(clocks["falling"]["model"], clocks["wrong_edge"]["model"])
        for row in clocks.values():
            self.assertEqual(row["logical"], dict(status="ok", checked=192, events=192, engine="interpreter"))
        self.assertEqual(clocks["falling"]["mismatches"], 0)
        self.assertEqual(clocks["wrong_edge"]["first"], [2])
        # Only the two rising events per case can differ. Independently count
        # changes in state between successive desired old and final values.
        sequence = [None]
        for old in range(4):
            for rst in (0, 1):
                for data in range(4):
                    sequence.extend((old, data if rst else 3))
        self.assertEqual(clocks["wrong_edge"]["mismatches"],
                         sum(a != b for a, b in zip(sequence, sequence[1:])))
