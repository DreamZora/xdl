"""Checked lexical owners in unsaved constant declarations and layout queries."""

import unittest

from xumi_tools.editor.syntax import TOKEN, format_text, symbols
from xumi_tools.editor.text import apply_changes, end_position
from . import test_server


EXAMPLE = """module Local[N:pos=13,const K=fit(N)](
    in data:uint[K],out q:uint[K]
) {
    const fn = (1)
    const fn fit(n:nat)->pos {
        let groups=$ceil_div(n,4)
        return groups*4
    }
    const fn active(n:nat)->bool { return n>1 }
    if active(K) {
        let stage=data
    } else {
        let stage=data & 0
    }
    drive q=stage
}"""


class Syntax(unittest.TestCase):
    def test_contextual_names_and_call_tokens(self):
        source = EXAMPLE.replace("$ceil_div(n,4)", "$uint_bits($packed_width(uint[n]))")
        for sep in ("\n", "\r\n"):
            raw = source.replace("\n", sep)
            text = format_text(raw)
            self.assertEqual(TOKEN.findall(raw), TOKEN.findall(text))
            self.assertEqual(text, format_text(text))
            self.assertIn("const fn fit(n: nat) -> pos", text)
            self.assertIn("let groups = $uint_bits($packed_width(uint[n]))", text)
            items = symbols("file:///Top.xum", text)
            rows = [(s["name"], s["kind"], s.get("containerName")) for s in items]
            self.assertEqual([row for row in rows if row[0] == "fn"], [("fn", 14, "Local")])
            self.assertIn(("fit", 12, "Local"), rows)
            self.assertIn(("K", 14, "Local"), rows)
            self.assertIn(("n", 13, "Local.fit"), rows)
            self.assertIn(("groups", 13, "Local.fit"), rows)
            self.assertIn(("n", 13, "Local.active"), rows)


class ConstantNames(test_server.LspClient):
    def send(self, method, params=None, **extra):
        if method == "initialize":
            params = {"capabilities": {
                "workspace": {"workspaceEdit": {"documentChanges": True}},
                "textDocument": {"rename": {"prepareSupport": True}},
            }}
        super().send(method, params, **extra)

    def test_private_owners_rename_and_error_recovery(self):
        text = EXAMPLE.replace("\n", "\r\n") + " // 😀 fit(N)"
        self.start("--compiler-session", "persistent")
        self.open(self.uri, text)
        self.assertEqual(self.diagnostics(self.uri, 1), [])
        doc = dict(uri=self.uri)

        def at(marker, word):
            start = text.index(marker) + marker.index(word)
            return dict(textDocument=doc, position=end_position(text[:start]))

        for marker, word, definition, count, new, want in [
            ("K=fit", "fit", "fit(n:nat)", 2, "align", text.replace("fit(", "align(", 2)),
            ("data:uint[K]", "K", "const K", 4, "WIDTH", text.replace("K", "WIDTH")),
            ("div(n,4)", "n", "fit(n:nat)", 2, "bytes",
             text.replace("fit(n:nat)", "fit(bytes:nat)").replace("div(n,4)", "div(bytes,4)")),
            ("groups*4", "groups", "let groups", 2, "pages", text.replace("groups", "pages")),
            ("active(K)", "active", "active(n:nat)", 2, "many", text.replace("active(", "many(")),
            ("const fn =", "fn", "const fn =", 1, "offset", text.replace("fn =", "offset =")),
        ]:
            with self.subTest(word=word):
                pos = at(marker, word)
                loc = self.request("textDocument/definition", **pos)
                self.assertEqual(loc["range"]["start"], at(definition, word)["position"])
                refs = self.request("textDocument/references", **pos, context={"includeDeclaration": True})
                self.assertEqual(len(refs), count)
                ready = self.request("textDocument/prepareRename", **pos)
                self.assertEqual(ready["placeholder"], word)
                result = self.request("textDocument/rename", **pos, newName=new)
                edit, = result["documentChanges"]
                self.assertEqual(edit["textDocument"]["version"], 1)
                self.assertEqual(apply_changes(text, [dict(range=e["range"], text=e["newText"])
                                                      for e in edit["edits"]]), want)

        pos = at("$ceil_div", "ceil_div")
        self.assertIsNone(self.request("textDocument/definition", **pos))
        self.change(self.uri, 2, dict(text=text.replace("div(n,4)", "div(n,0)")))
        issue, = self.diagnostics(self.uri, 2)
        self.assertEqual(issue["code"], "E_DIV")
        self.change(self.uri, 3, dict(text=text))
        self.assertEqual(self.diagnostics(self.uri, 3), [])
        self.assertEqual(self.request("textDocument/definition", **at("K=fit", "fit"))["range"]["start"],
                         at("fit(n:nat)", "fit")["position"])
        self.shutdown()

    def test_unselected_binding_makes_a_constant_ambiguous(self):
        text = """module Probe[N:pos=3, const K=N+1](in x:bit,out q:uint[K]) {
    if 0==1 { let K=x let held=K }
    drive q=K
}"""
        self.start()
        self.open(self.uri, text)
        self.assertEqual(self.diagnostics(self.uri, 1), [])
        for name in ("K=N", "K }"):
            pos = dict(textDocument={"uri": self.uri}, position=end_position(text[:text.index(name)]))
            self.assertIsNone(self.request("textDocument/definition", **pos))
        self.shutdown()

    def prepare(self, text, word):
        at = dict(textDocument={"uri": self.uri}, position=end_position(text[:text.index(word)]))
        ticket = self.request("textDocument/prepareRename", **at)
        self.assertEqual(ticket["placeholder"], word)
        return at

    def test_local_function_and_type_do_not_rename_constructor_labels(self):
        text = """module Probe[N:pos=3, const K=span(N)](
    in x:uint[K], out value:uint[$packed_width(Point)], out marker:bit
) {
    const fn span(n:nat) -> nat { return n + 1 }
    struct Point { Point:uint[K], span:bit }
    let p:Point = Point(Point=x, span=0) // span(N) and Point
    drive marker = p.span
    drive value = pack(p)
}"""
        self.start()
        self.open(self.uri, text)
        self.assertEqual(self.diagnostics(self.uri, 1), [])
        for old, new, wanted in [
            ("span", "size", text.replace("span(", "size(", 2)),
            ("Point", "Pair", text.replace("Point", "Pair", 2)
                                  .replace("p:Point = Point(", "p:Pair = Pair(")),
        ]:
            with self.subTest(old=old):
                at = self.prepare(text, old)
                result = self.request("textDocument/rename", **at, newName=new)
                part, = result["documentChanges"]
                self.assertEqual(part["textDocument"], {"uri": self.uri, "version": 1})
                edits = [dict(range=e["range"], text=e["newText"]) for e in part["edits"]]
                self.assertEqual(apply_changes(text, edits), wanted)
        self.shutdown()

    def test_rename_cannot_capture_an_existing_legacy_call(self):
        # Both versions would compile, but capturing bits(16) changes q from 22 to 34.
        text = """module Guard[N:pos=16, const A=extra(N), const B=bits(N)](out q:uint[8]) {
    const fn extra(n:nat) -> nat { return n + 1 }
    drive q=A+B
}"""
        self.start()
        self.open(self.uri, text)
        self.assertEqual(self.diagnostics(self.uri, 1), [])
        at = self.prepare(text, "extra")
        self.send("textDocument/rename", dict(at, newName="bits"), id=12)
        reply = self.receive()
        self.assertEqual((reply["id"], reply["error"]["code"]), (12, -32602))
        self.assertNotIn("result", reply)
        self.shutdown()

    def test_clock_specification_words_are_not_function_calls(self):
        text = """module Clocked[const CLK_HZ = 100000000, const K = hz(1)](in clk:clock, out q:uint[K]){
    const fn hz(value: pos) -> pos { return value }
    const timing = 2
    timing clock clk = hz(CLK_HZ)
    drive q=0
}"""
        self.start()
        self.open(self.uri, text)
        self.assertEqual(self.diagnostics(self.uri, 1), [])
        at = self.prepare(text, "hz")
        result = self.request("textDocument/rename", **at, newName="size")
        part, = result["documentChanges"]
        edits = [dict(range=e["range"], text=e["newText"]) for e in part["edits"]]
        self.assertEqual(apply_changes(text, edits), text.replace("hz(", "size(", 2))
        for marker in ("timing clock", "hz(CLK_HZ)"):
            position = end_position(text[:text.index(marker)])
            self.assertIsNone(self.request("textDocument/definition",
                                           textDocument={"uri": self.uri}, position=position))
        self.shutdown()
