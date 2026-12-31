"""Check endpoint identity independently of width, connection order and field order."""

from copy import deepcopy
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from xumi_tools.wiring import read_contract
from xumi_tools.wiring.check import exports, verify

HERE = Path(__file__).resolve().parent
FIXTURE = HERE.parents[1] / "stage91/composition/fixture"
ROOTS = [FIXTURE / "blocks", FIXTURE / "storage"]
COMPILER = Path(os.environ.get("XUMI", "target/release/xumi")).resolve()


@unittest.skipUnless(COMPILER.is_file(), "build xumi or set XUMI")
class InterfaceWiring(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ir, cls.mapping = exports(COMPILER, FIXTURE / "Top.xum",
                                      params=["W=3", "N=3"], library_roots=ROOTS)

    def setUp(self):
        self.spec, self.layouts = read_contract(HERE / "pipeline.json")

    def check(self):
        return verify(self.spec, self.layouts, self.ir, self.mapping)["checked"]

    def test_checked_sites_and_transitive_ownership(self):
        report = self.check()
        self.assertEqual(len(report), 16)
        self.assertEqual(len(self.mapping["sources"]), 5)
        self.assertIn(str(ROOTS[1] / "parts/regbank.xum"), self.mapping["sources"])
        pin = report["Top.mirror.b.ready"]
        self.assertIn("Stage.xum:4:58-63", pin["field"]["declaration"])
        self.assertIn("Top.xum:17:76-81", pin["expression"])
        self.assertIn("Top.dst.ready", pin["references"][0])
        self.assertIn("Top.u[2].a.ready", report["Top.back[1]"]["references"][0])
        self.assertIn("Stage.xum:6:60-65", report["Top.u[1].bank.load"]["expression"])

    def test_flat_and_source_paths_share_one_endpoint(self):
        checks = self.spec["checks"]
        alias = "Top.mirror.b_ready"
        checks[alias] = ["input", 1, "dst_ready"]
        with self.assertRaisesRegex(ValueError, "also specified by Top.mirror.b.ready"):
            self.check()
        del checks["Top.mirror.b.ready"]
        self.assertIn(alias, self.check())
        del checks[alias]
        with self.assertRaisesRegex(ValueError, "Top.mirror.b.ready: missing input contract"):
            self.check()

    def test_indices_do_not_turn_into_unchecked_paths(self):
        checks = self.spec["checks"]
        checks["Top.u[1].a.valid"] = ["input", 1, "v[0]"]
        with self.assertRaisesRegex(ValueError, r"expected Top.v\[0\].*got Top.v\[1\]"):
            self.check()
        checks["Top.u[1].a.valid"] = ["input", 1, "v[1]"]
        checks["Top.u[2].a.missing"] = ["input", 1, "v[2]"]
        with self.assertRaisesRegex(ValueError, "expected one declared interface field"):
            self.check()

    def test_inconsistent_map_cannot_stand_in_for_ir(self):
        self.mapping = deepcopy(self.mapping)
        top = self.mapping["definitions"]["Top"]
        top["interface_pins"]["dst_ready"]["path"] = "src.valid"
        with self.assertRaisesRegex(ValueError, "inconsistent interface pins"):
            self.check()

    def test_explicit_files_and_nondefault_parameters(self):
        libraries = [f"demo.pipe={ROOTS[0]}/demo/pipe.xum",
                     f"parts.regbank={ROOTS[1]}/parts/regbank.xum"]
        ir, mapping = exports(COMPILER, FIXTURE / "Top.xum", params=["N=1", "W=5"],
                              libraries=libraries)
        checks = {"Top.u[0].a.data": ["input", 5, "d[0]"]}
        self.assertEqual(len(verify(dict(top="Top", checks=checks), {}, ir, mapping)["checked"]), 1)

    def test_multidimensional_coordinate(self):
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / "Grid.xum"
            source.write_text("""module Grid(in d:bit, out q:bit) {
                for i in 2 { for j in 2 { let cell_value[i][j]=d } }
                drive q=cell_value[1][0]
            }""")
            checks = {"Grid.q": ["drive", 1, "cell_value[1][0]"],
                      "Grid.cell_value[1][0]": ["bind", 1, "d"]}
            report = verify(dict(top="Grid", checks=checks), {}, *exports(COMPILER, source))
            self.assertIn("Grid.cell_value[1][0]", report["checked"]["Grid.q"]["references"][0])

    def test_reject_changed_binding_even_if_width_matches(self):
        self.mapping = deepcopy(self.mapping)
        mirror = self.mapping["definitions"]["Top"]["instances"]["mirror"]
        mirror["pins"]["b_ready"]["references"] = ["src_valid"]
        with self.assertRaisesRegex(ValueError, "expected references .*dst_ready.*got .*src_valid"):
            self.check()

    def test_edits_and_recovery_against_cycles_and_both_rtl_formats(self):
        from .__main__ import replay

        self.assertEqual(replay(COMPILER), json.loads((HERE / "results.json").read_text()))
