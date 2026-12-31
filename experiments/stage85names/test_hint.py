"""Offline tests for conservatively locating roles before asking Rust to validate."""
import unittest

from . import locate, preview, sites


class Locator(unittest.TestCase):
    def setUp(self):
        self.top = "Top.xum"
        self.files = {
            self.top: "module T(in accept_data:bit, out q:bit) {\r\n"
                      "  inst a = Leaf(x=accept_data)\r\n"
                      "  inst b = Leaf(x=accept_data)\r\n"
                      "  drive q = a.accept & b.accept // a.accept, accept_data_1\r\n}",
            "Leaf.xum": "module Leaf(in x:bit, out accept:bit) { drive accept = x }",
        }
        self.primary = dict(file=self.top, line=4, column=15, end_column=21)
        self.error = dict(code="E_NAME", message="expected an identifier, got accept (reserved word)",
                          primary=self.primary)

    def test_multiple_callers_and_comments(self):
        proposal = locate(self.top, self.files, self.error)
        self.assertEqual(len(sites(proposal)), 4)
        self.assertEqual(proposal["proposed"], "accept_data_1")
        after = preview(self.files, proposal)
        self.assertIn("a.accept_data_1 & b.accept_data_1 // a.accept, accept_data_1\r\n", after[self.top])
        self.assertIn("drive accept_data_1 = x", after["Leaf.xum"])
        self.assertNotIn("drive accept_data_1", self.files["Leaf.xum"])

    def test_contexts_keep_keyword_and_builtin(self):
        more = "module Channel() { accept link(ready) }"
        files = {**self.files, "C.xum": more}
        self.assertEqual(preview(files, locate(self.top, files, self.error))["C.xum"], more)
        files = {k: v.replace("accept", "slice") for k, v in self.files.items()}
        error = dict(self.error, message=self.error["message"].replace("accept", "slice"),
                     primary=dict(self.primary, end_column=20))
        files["Leaf.xum"] = files["Leaf.xum"].replace("= x", "= slice(y, 0, 0)")
        result = preview(files, locate(self.top, files, error))
        self.assertIn("drive slice_data_1 = slice(y, 0, 0)", result["Leaf.xum"])

    def test_ambiguous_or_unchecked(self):
        for bad in ("module Other(out accept:bit) {}", "module Leaf() {}", "module Z() { x.accept }",
                    "module Z() { let accept = 0 }", "module Z() { if X == 2 {} }", "import A from \"x.xum\""):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                locate(self.top, {**self.files, "other.xum": bad}, self.error)

    def test_no_edit_public_or_stale_or_wrong_diagnostic(self):
        with self.assertRaises(ValueError):
            locate("Leaf.xum", self.files, self.error)
        for error in (dict(self.error, primary=dict(self.primary, column=3)),
                      dict(self.error, code="E_RESET"), dict(self.error, message="different")):
            with self.assertRaises(ValueError):
                locate(self.top, self.files, error)
        proposal = locate(self.top, self.files, self.error)
        changed = dict(self.files)
        changed[self.top] = changed[self.top].replace("a.accept", "a.ready")
        with self.assertRaises(ValueError):
            preview(changed, proposal)
