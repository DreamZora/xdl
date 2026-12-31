from dataclasses import replace
import unittest

from .frontend import compile_source
from .ir import Expr
from .verify_ir import verify
from ..example_history import ROOT


class IRTests(unittest.TestCase):
    def test_long_chain(self):
        expression = " ^ ".join(["a"] * 1200)
        design = compile_source("module Chain(in a: bit, out b: bit) { drive b = " + expression + " }")
        self.assertEqual(design.rtl().count(" ^ "), 1199)

    def test_type_and_source_use(self):
        source = (ROOT / "examples/adder/next.xdl").read_text()
        d = compile_source(source, {"W": 1})
        self.assertEqual(d.params, {"W": 1})
        self.assertEqual(d.inputs, {"a": 1, "b": 1, "cin": "bit"})
        add = d.wires["wide"]
        self.assertEqual((add.op, add.width), ("+&", 2))
        self.assertEqual([(a.op, a.kind, a.value) for a in add.args],
                         [("ref", 1, "a"), ("ref", 1, "b")])
        self.assertEqual((d.drives["sum_out"].kind, d.drives["carry"].kind), (1, "bit"))
        self.assertEqual((d.drives["sum_out"].value, d.drives["carry"].value), (0, 1))
        self.assertEqual(d.locations["a"].line, 2)
        self.assertEqual(add.args[0].at.line, 5)
        for node in d.nodes():
            at = node.at
            self.assertTrue(source.splitlines()[at.line - 1][at.column - 1:].startswith(at.text))
            self.assertFalse(hasattr(node, "sv"))

    def test_shared_condition_in_dependency_order(self):
        d = compile_source((ROOT / "examples/blink/step.xdl").read_text())
        self.assertEqual(d.owners["led"], "default")
        cond = d.updates["count"].args[0]
        self.assertIs(d.updates["lit"].args[0], cond)
        ids = {}
        for i, node in enumerate(d.nodes()):
            self.assertNotIn(node, ids)
            for child in node.args:
                self.assertLess(ids[child], i)
            ids[node] = i
        self.assertIn(cond, ids)
        self.assertEqual(cond.value, "tick")

    def test_verifier_rejects_damaged_nodes(self):
        d = compile_source((ROOT / "examples/adder/next.xdl").read_text())
        wide = d.wires["wide"]
        for broken in (replace(wide, kind=8), replace(wide, args=wide.args[:1]),
                       replace(wide, op="unknown"),
                       Expr("const", 9, wide.at, value=512),
                       Expr("ref", 9, wide.at, value="wide")):
            with self.subTest(node=broken), self.assertRaisesRegex(ValueError, "E_IR"):
                d.wires["wide"] = broken
                verify(d)
        d.wires["wide"] = wide
        d.drives["carry"] = replace(d.drives["carry"], value=9)
        with self.assertRaisesRegex(ValueError, "E_IR.*bit_at"):
            verify(d)

    def test_verifier_checks_crossings_and_reset(self):
        d = compile_source((ROOT / "examples/clocks/level.xdl").read_text())
        root = d.drives["seen_out"]
        for source, reason in (("held", "unchecked crossing"), ("xumi$sampled$meta", "escapes")):
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, "E_IR.*" + reason):
                d.drives["seen_out"] = replace(root, value=source)
                verify(d)
        d.drives["seen_out"] = root
        del d.initial["held"]
        with self.assertRaisesRegex(ValueError, "E_IR.*reset coverage"):
            verify(d)

    def test_missing_owners_follow_source_order(self):
        source = """module M(in c: clock,
            out q: bit,
            in a: bit) { domain src = rising(c) reset none sync src { drive q = a } }"""
        with self.assertRaisesRegex(ValueError, "2:.*E_DOMAIN.*'q'"):
            compile_source(source)
