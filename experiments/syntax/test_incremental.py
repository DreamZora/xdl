"""Black-box edit sequences. Each comparison starts a fresh second compiler."""

import unittest

from .project import Project


SOURCES = {
    "top.xum": """module Top[W: pos = 8](
        in a: uint[W], in b: bit, out y: uint[W], out other: bit
    ) {
        inst u = Middle[W = W + 1](a = a)
        inst s = Sibling(b = b)
        drive y = u.y
        drive other = s.y
    }""",
    "middle.xum": """module Middle[W: pos = 4](in a: uint[W - 1], out y: uint[W - 1]) {
        let local_a = a
        inst v = Leaf[W = W - 1](a = local_a)
        let result = v.y
        drive y = result
    }""",
    "leaf.xum": """module Leaf[W: pos = 2](in a: uint[W], out y: uint[W])
        where W <= 16 {
        drive y = a
    }""",
    "sibling.xum": "module Sibling(in b: bit, out y: bit) { drive y = !b }",
}


class IncrementalTests(unittest.TestCase):
    def setUp(self):
        self.project = Project()
        self.sources = SOURCES.copy()

    def compare(self, **params):
        hot = self.project.build(self.sources, "Top", params)
        cold = Project().build(self.sources, "Top", params)
        self.assertEqual(hot.rtl(), cold.rtl())
        self.assertEqual(hot.ir(), cold.ir())
        self.assertCountEqual([*hot.rebuilt, *hot.reused], hot.definitions)
        return hot

    def diagnostic(self, **params):
        messages = []
        for compiler in (self.project, Project()):
            with self.assertRaises(ValueError) as error:
                compiler.build(self.sources, "Top", params)
            messages.append(str(error.exception))
        self.assertEqual(*messages)
        return messages[0]

    def test_forwarding_and_canonical_parameters(self):
        # The W on each right hand side belongs to the caller, not the callee.
        initial = self.compare()
        expected = ["Top", "Middle$W$9", "Leaf$W$8", "Sibling"]
        self.assertCountEqual(initial.rebuilt, expected)
        self.assertCountEqual(self.compare(W=8).reused, expected)
        changed = self.compare(W=13)
        self.assertCountEqual(changed.rebuilt, ["Top", "Middle$W$14", "Leaf$W$13"])
        self.assertCountEqual(changed.reused, ["Sibling"])
        self.assertNotEqual(changed.rtl(), initial.rtl())
        self.assertCountEqual(self.compare(W=13).reused, changed.definitions)

    def test_body_only_edit(self):
        old = self.compare().rtl()
        self.sources["leaf.xum"] = SOURCES["leaf.xum"].replace("drive y = a", "drive y = a +% 1")
        changed = self.compare()
        self.assertNotEqual(changed.rtl(), old)
        self.assertCountEqual(changed.rebuilt, ["Top", "Middle$W$9", "Leaf$W$8"])
        self.assertCountEqual(changed.reused, ["Sibling"])
        self.assertCountEqual(self.compare().reused, changed.definitions)

    def test_constraint_and_type_errors_do_not_survive_repair(self):
        self.compare(W=16)
        message = self.diagnostic(W=17)
        self.assertIn("Top.u.v", message)
        self.assertIn("17", message)
        fixed = SOURCES["leaf.xum"].replace("W <= 16", "W <= 32")
        self.sources["leaf.xum"] = fixed
        expected = self.compare(W=17).rtl()
        self.sources["leaf.xum"] = fixed.replace("drive y = a", "drive y = bit_at(a, 0)")
        self.assertIn("Top.u.v", self.diagnostic(W=17))
        self.sources["leaf.xum"] = fixed
        self.assertEqual(self.compare(W=17).rtl(), expected)

    def test_delete_move_rename_and_cycle(self):
        before = self.compare()
        self.assertIn("xumi:leaf.xum:1:8", before.rtl())
        expected = before.rtl().replace("xumi:leaf.xum:", "xumi:moved.xum:")
        leaf = self.sources.pop("leaf.xum")
        self.diagnostic()
        self.sources["moved.xum"] = leaf
        moved = self.compare()
        self.assertEqual(moved.rtl(), expected)
        self.assertEqual(moved.rtl(comments=False), before.rtl(comments=False))
        self.sources["moved.xum"] = leaf.replace("module Leaf", "module Other")
        self.diagnostic()
        self.sources["moved.xum"] = leaf.replace(
            "drive y = a", "inst back = Middle[W = W + 1](a = a) drive y = back.y"
        )
        self.diagnostic()
        self.sources["moved.xum"] = leaf
        self.assertEqual(self.compare().rtl(), expected)

    def test_binding_error_points_to_nested_instance(self):
        self.compare()
        for binding in ("wrong = local_a", "a = bit_at(local_a, 0)"):
            with self.subTest(binding=binding):
                self.sources["middle.xum"] = SOURCES["middle.xum"].replace("a = local_a", binding)
                message = self.diagnostic()
                self.assertIn("Top.u.v", message)
                self.assertIn("Leaf$W$8", message)
                self.assertIn("middle.xum:", message)

    def test_deep_hierarchy_independent_of_warmup(self):
        # A cold compiler used to exhaust the Python call stack here.
        files = {str(i): f"module M{i}(in a: bit, out y: bit) {{ "
                         f"inst u = M{i+1}(a = a) drive y = u.y }}"
                 for i in range(255)}
        files["255"] = "module M255(in a: bit, out y: bit) { drive y = a }"
        self.project.build(files, "M128")
        warm = self.project.build(files, "M0")
        cold = Project().build(files, "M0")
        self.assertEqual(len(warm.reused), 128)
        self.assertEqual(warm.rtl(), cold.rtl())
        self.assertEqual(warm.ir(), cold.ir())

    def test_changed_signature_rechecks_parents(self):
        initial = self.compare()
        self.sources["leaf.xum"] = SOURCES["leaf.xum"].replace("out y:", "out z:").replace(
            "drive y =", "drive z =")
        self.assertIn("E_NAME", self.diagnostic())
        self.sources["middle.xum"] = SOURCES["middle.xum"].replace("v.y", "v.z")
        fixed = self.compare()
        self.assertEqual(fixed.reused, ("Sibling",))
        self.assertNotEqual(initial.ir(), fixed.ir())

    def test_root_switch_and_unreachable_edits(self):
        self.compare()
        self.sources["unused.xum"] = "module U(in x: bit, out q: bit) { drive q = x }"
        self.assertEqual(self.compare().rebuilt, ())
        middle = self.project.build(self.sources, "Middle", {"W": 9})
        self.assertCountEqual(middle.reused, ("Middle", "Leaf$W$8"))
        self.assertEqual(middle.rtl(), Project().build(self.sources, "Middle", {"W": 9}).rtl())
        self.assertCountEqual(self.compare().reused, ("Middle$W$9", "Leaf$W$8"))
