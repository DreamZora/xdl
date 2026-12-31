"""Keep source provenance distinct from names, widths and behavioral equivalence."""
from copy import deepcopy
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from experiments.stage93.boundary.fresh.__main__ import stimulus
from xumi_tools.wiring import read_contract
from xumi_tools.wiring.check import exports, verify


HERE = Path(__file__).resolve().parent
PIPELINE = HERE.parent / "stage91/composition/fixture"
INSPECTION = HERE.parent / "stage93/boundary/fresh"
XUMI = Path(os.environ.get("XUMI", "target/release/xumi")).resolve()


@unittest.skipUnless(XUMI.is_file(), "build xumi or set XUMI")
class LinkCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ir, cls.mapping = exports(XUMI, PIPELINE / "Top.xum", params=["N=3", "W=3"],
                                      library_roots=[PIPELINE / "blocks", PIPELINE / "storage"])

    def setUp(self):
        self.spec, _ = read_contract(HERE / "pipeline.json")

    def check(self):
        return verify(self.spec, {}, self.ir, self.mapping)["checked"]

    def test_both_directions_and_local_aliases(self):
        checked = self.check()
        self.assertEqual(len(checked), 12)
        for target, via, expected in [
            ("Top.u[1].a.data", "Top.d[1]", "Top.u[0].b.data"),
            ("Top.u[2].a.valid", "Top.v[2]", "Top.u[1].b.valid"),
            ("Top.u[1].b.ready", "Top.back[1]", "Top.u[2].a.ready"),
        ]:
            with self.subTest(endpoint=target):
                row = checked[target]
                self.assertIn(via, row["references"][0])
                self.assertIn(expected, row["through"][via]["references"][0])
        self.assertFalse(checked["Top.dst.valid"]["through"])
        self.assertIn("Top.u[0].a.ready", checked["Top.src.ready"]["references"][0])

    def test_no_bypassing_a_changed_intermediate_map(self):
        self.mapping = deepcopy(self.mapping)
        via = self.mapping["definitions"]["Top"]["signals"]["back$gen$1"]
        via["drivers"]["bind"]["references"] = ["dst_ready"]
        with self.assertRaisesRegex(ValueError, r"Top.u\[1\].b.ready.*via Top.back\[1\].*got .*dst_ready"):
            self.check()

    def test_source_binding_must_match_the_real_pin(self):
        self.mapping = deepcopy(self.mapping)
        pins = self.mapping["definitions"]["Top"]["instances"]["u$gen$0"]["pins"]
        pins["b_data"]["wire"] = "u$gen$1.b_data"
        with self.assertRaisesRegex(ValueError, r"Top.u\[0\].b.data.*expected u\$gen\$0.b_data"):
            self.check()

    def test_links_reject_bad_endpoints_and_conflicting_contracts(self):
        for pair, message in [
            (["u[0].a", "src"], "expected source, got sink"),
            (["src", "mirror.a"], "incompatible direction or type"),
            (["src", "u[0].missing"], "missing interface"),
            (["src", "u[0].bank.d"], "direct child"),
            (["src", "u[0].a", "u[1].a"], "expected .*from, to"),
            (["src", "u[1].a"], r"expected Top.src.data .*got Top.u\[0\].b.data"),
        ]:
            self.spec["links"]["Top"] = [pair]
            with self.subTest(pair=pair), self.assertRaisesRegex(ValueError, message):
                self.check()
        self.spec["links"]["Top"] = [["src", "u[0].a"]]
        self.spec["checks"] = {"Top.u$gen$0.a_data": ["input", 3, "d[0]"]}
        with self.assertRaisesRegex(ValueError, "also specified by"):
            self.check()

    def test_local_extra_field_and_reordering(self):
        with TemporaryDirectory() as tmp:
            top = Path(tmp) / "copy.xum"
            self.spec = {"top": "copy", "links": {"copy": [["a", "b"]]}}
            body = """module copy(sink a:A, source b:B) {
                interface A { out x:bit, out y:bit }
                interface B { out x:bit }
                drive b.x=a.x
            }"""
            top.write_text(body)
            self.ir, self.mapping = exports(XUMI, top)
            with self.assertRaisesRegex(ValueError, r"copy.a.y .*no matching field on b"):
                self.check()
            top.write_text(body.replace("B { out x:bit", "B { out y:bit, out x:bit")
                           .replace("drive b.x", "drive b.y=a.y drive b.x"))
            self.ir, self.mapping = exports(XUMI, top)
            self.assertEqual(set(self.check()), {"copy.b.x", "copy.b.y"})


@unittest.skipUnless(XUMI.is_file(), "build xumi or set XUMI")
class DriverOrigins(unittest.TestCase):
    def test_generated_alias_chain_does_not_consume_the_python_stack(self):
        spec = {"top": "chain", "checks": {"chain.done": ["drive", 1, ["origin", "start"]]}}
        with TemporaryDirectory() as tmp:
            top = Path(tmp) / "chain.xum"
            top.write_text("""module chain(in start:bit, in other:bit, out done:bit) {
                let tmp[0] = start
                for i in 600 { if i>0 { let tmp[i] = tmp[i-1] } }
                drive done = tmp[599]
            }""")
            report = verify(spec, {}, *exports(XUMI, top))
            self.assertEqual(len(report["checked"]["chain.done"]["through"]), 600)
            top.write_text(top.read_text().replace("= start", "= other"))
            with self.assertRaisesRegex(ValueError, r"via chain.tmp\[0\].*expected chain.start.*got chain.other"):
                verify(spec, {}, *exports(XUMI, top))

    def test_port_coverage_does_not_certify_an_alias(self):
        from subprocess import run

        original = (INSPECTION / "inspection.xum").read_text()
        previous, _ = read_contract(INSPECTION / "wiring.json")
        del previous["checks"]["inspection.clear_west"]
        spec, _ = read_contract(HERE / "inspection.json")
        root = INSPECTION / "lib"
        samples = stimulus(json.loads((INSPECTION / "samples.json").read_text()), False)
        with TemporaryDirectory() as tmp:
            top = Path(tmp) / "inspection.xum"

            def export(text):
                top.write_text(text)
                return exports(XUMI, top, library_roots=[root])

            expected = verify(spec, {}, *export(original))
            bad = export(original.replace("west.ack | ack_all", "east.ack | ack_all"))
            self.assertEqual(len(verify(previous, {}, *bad)["checked"]), 32)
            with self.assertRaisesRegex(ValueError,
                r"inspection.right.item.ack.*via inspection.clear_west.*inspection.xum:13:31-34"
                r".*expected inspection.west.ack.*got inspection.east.ack"):
                verify(spec, {}, *bad)
            sim = run([XUMI, top, "--library-root", root, "--sim", "-"], input=samples,
                      capture_output=True, text=True, timeout=15)
            self.assertEqual(sim.returncode, 1)
            self.assertIn("E_MISMATCH: sample 5", sim.stderr)
            self.assertIn("west_saved", sim.stderr)

            chain = original.replace("let clear_west = west.ack | ack_all",
                                     "let first = west.ack let second = first "
                                     "let clear_west = second | ack_all")
            report = verify(spec, {}, *export(chain))["checked"]["inspection.right.item.ack"]
            self.assertEqual(set(report["through"]),
                             {"inspection." + key for key in ["clear_west", "first", "second"]})
            self.assertEqual(verify(spec, {}, *export(original)), expected)

    def test_origin_stops_at_state_and_does_not_hide_logic(self):
        spec = {"top": "timer", "checks": {"timer.q": ["drive", 1, ["origin", "a"]]}}
        with TemporaryDirectory() as tmp:
            top = Path(tmp) / "timer.xum"
            for alias, reason in [("old", "got timer.old"), ("a | a", r"got .*\|")]:
                top.write_text("""module timer(in clk:clock,in rst:bit,in a:bit,out q:bit) {
                    sync rising(clk) reset high(rst) {
                        reg old:bit=0
                        let tmp=EXPR
                        next old=a
                        drive q=tmp
                    }
                }""".replace("EXPR", alias))
                with self.subTest(alias=alias), self.assertRaisesRegex(ValueError, reason):
                    verify(spec, {}, *exports(XUMI, top))
