import unittest

from xumi_tools.editor.syntax import symbols
from xumi_tools.editor.text import offset
from .test_layout import FUNCTION, PUBLIC


class Outline(unittest.TestCase):
    def outline(self, source):
        uri = "file:///tmp/example.xum"
        result = symbols(uri, source)
        for item in result:
            loc = item["location"]
            self.assertEqual(uri, loc["uri"])
            start = offset(source, loc["range"]["start"])
            end = offset(source, loc["range"]["end"])
            self.assertEqual(source[start:end], item["name"])
        return [(s["name"], s["kind"], s.get("containerName")) for s in result]

    def test_duplicate_spellings_have_distinct_owners(self):
        outline = self.outline((PUBLIC / "ClaimSet.xum").read_text())
        self.assertEqual(outline.count(("N", 14, "ClaimSet")), 1)
        self.assertEqual([n for n in outline if n[0] == "N"], [("N", 14, "ClaimSet")])
        for name, kind in [("Load", 10), ("Claim", 23), ("Snapshot", 11), ("prefer", 12),
                           ("i", 14), ("src", 8), ("dst", 8)]:
            self.assertIn((name, kind, "ClaimSet"), outline)
        self.assertIn(("Single", 22, "ClaimSet.Load"), outline)
        self.assertIn(("remaining", 8, "ClaimSet.Claim"), outline)
        self.assertIn(("data", 8, "ClaimSet.Snapshot"), outline)
        self.assertIn(("data", 8, "ClaimSet.Choice"), outline)
        self.assertIn(("first", 13, "ClaimSet.prefer"), outline)
        self.assertEqual(outline.count(("first", 13, "ClaimSet")), 2)  # Both source branches.
        self.assertIn(("load", 13, "ClaimSet"), outline)
        self.assertEqual(len(outline), 38)

    def test_lexer_outline_preserves_contextual_identifiers(self):
        text = ("module for(in fn:bit, out source:bit) { "
                "let sink = fn let enum = sink let struct = enum "
                "let interface = struct let return = interface drive source = return }")
        outline = self.outline(text)
        self.assertEqual([r[0] for r in outline], "for fn source sink enum struct interface return".split())
        self.assertTrue(all(r[2] == "for" for r in outline[1:]))

    def test_private_scope_and_library_template(self):
        outline = self.outline(FUNCTION)
        self.assertIn(("side", 13, "Pick.greater"), outline)
        self.assertEqual([r for r in outline if r[0] == "a"],
                         [("a", 8, "Pick"), ("a", 13, "Pick.greater")])
        outline = self.outline((PUBLIC / "library" / "XPopCount.xum").read_text())
        self.assertEqual([r for r in outline if r[0] == "chunk"], [("chunk", 19, "XPopCount")])
        self.assertIn(("i", 14, "XPopCount"), outline)
