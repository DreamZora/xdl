from pathlib import Path
import unittest

from xumi_tools.editor.server import CAPABILITIES, formatting
from xumi_tools.editor.syntax import TOKEN, format_text
from xumi_tools.editor.text import apply_changes, position, units
from ..editor.test_server import LspClient, span

RANGE = "textDocument/rangeFormatting"
OPTIONS = dict(tabSize=2, insertSpaces=True)


def selection(start, end):
    return dict(start=position(*start), end=position(*end))


class Layout(unittest.TestCase):
    def test_signed_delays_and_binary_operators(self):
        text = ("output q relative rising(clk) min -0.05ns max+ 1_000ps\r\n"
                "let p=min-1+max\nlet q=x+%y-%z+&w// min - 3ns  \n")
        expected = ("output q relative rising(clk) min -0.05ns max +1_000ps\r\n"
                    "let p = min - 1 + max\nlet q = x +% y -% z +& w // min - 3ns  \n")
        self.assertEqual(format_text(text), expected)
        self.assertEqual(format_text(expected), expected)
        for before, after in zip(text.split("\n"), expected.split("\n"), strict=True):
            self.assertEqual(TOKEN.findall(before), TOKEN.findall(after))
        board = Path("experiments/stage30c/probe.xumt").read_text()
        self.assertEqual(format_text(board), board)

    def test_prevent_large_indentation_expansion(self):
        text = "{" * 8 + "\na\nb\nc\n" + "}" * 8
        exact = format_text(text, " " * 16)
        self.assertEqual(format_text(text, " " * 16, max_chars=len(exact)), exact)
        with self.assertRaisesRegex(ValueError, "editor limit"):
            format_text(text, " " * 16, max_chars=len(exact)-1)

    def test_last_line_and_unchanged_outside(self):
        self.assertTrue(CAPABILITIES["documentRangeFormattingProvider"])
        text = "module  M {\r\nlet x=y\r\n  } // 😀"
        edit, = formatting(text, OPTIONS, selection((2, 2), (2, 9)))
        self.assertEqual(edit, dict(range=span(2, 0, 9), newText="} // 😀"))
        self.assertEqual(formatting(text, OPTIONS, span(1, 1, 1)), [])


class Selection(LspClient):
    def test_live_buffer_half_open_range_and_utf16_rejection(self):
        self.start()
        doc = dict(uri=self.uri)
        text = ("module M(in x:bit,out y:bit){\r\n// 😀  \r\nlet a=x\r\n"
                "drive y=a\r\n}\r\n")
        self.open(self.uri, text)
        self.assertEqual(self.diagnostics(self.uri, 1), [])
        for broken in (None, span(1, 4, 5), selection((2, 0), (1, 0)), span(3, 1, 25)):
            self.send(RANGE, dict(textDocument=doc, options=OPTIONS, range=broken), id=3)
            self.assertEqual(self.receive()["error"]["code"], -32602)
        selected = selection((1, 3), (3, 0))
        edit, = self.request(RANGE, textDocument=doc, options=OPTIONS, range=selected)
        self.assertEqual(edit, dict(range=selection((1, 0), (2, 7)), newText="  // 😀  \r\n  let a = x"))
        change = dict(range=edit["range"], text=edit["newText"])
        changed = apply_changes(text, [change])
        self.assertEqual(changed, text.replace("// 😀  \r\nlet a=x", edit["newText"]))
        self.change(self.uri, 2, change)
        self.assertEqual(self.diagnostics(self.uri, 2), [])
        self.assertEqual(self.request(RANGE, textDocument=doc, options=OPTIONS, range=selected), [])
        opts = dict(tabSize=8, insertSpaces=False)
        tweak, = self.request(RANGE, textDocument=doc, options=opts, range=span(3, 0, 1))
        self.assertEqual(tweak["newText"], "\tdrive y = a")
        self.close(self.uri)
        self.assertEqual(self.diagnostics(self.uri), [])
        self.send(RANGE, dict(textDocument=doc, options=OPTIONS, range=selected), id=4)
        self.assertEqual(self.receive()["error"]["code"], -32602)
        self.shutdown()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_image_cannot_be_range_formatted(self):
        root = Path("experiments/stage31editor/fixture").resolve()
        self.start("--project", root/"xumi.toml")
        image = root/"code.hex"
        uri = image.as_uri()
        self.open(uri, image.read_text())
        self.assertEqual(self.diagnostics(uri, 1), [])
        self.assertEqual(self.request(RANGE, textDocument=dict(uri=uri),
                                      options=OPTIONS, range=span(0, 0, 1)), [])
        self.shutdown()
