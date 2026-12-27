import unittest

from xdl_tools.editor.syntax import format_text, symbols


class ImportSyntax(unittest.TestCase):
    def test_paths_comments_and_symbols(self):
        text = ('library  Blocks{\r\nexport   Buffer from "../💡  a//} export P.xdl" // " {\r\n'
                'private Leaf from "detail/Leaf.xdl"\r\n}\r\n')
        expected = ('library Blocks {\r\n    export Buffer from "../💡  a//} export P.xdl" // " {\r\n'
                    '    private Leaf from "detail/Leaf.xdl"\r\n}\r\n')
        self.assertEqual(format_text(text), expected)
        self.assertEqual(format_text(expected), expected)
        entries = symbols("file:///lib.xdl", text)
        self.assertEqual([(e["name"], e.get("containerName")) for e in entries],
                         [("Blocks", None), ("Buffer", "Blocks"), ("Leaf", "Blocks")])
        with self.assertRaisesRegex(ValueError, "quote"):
            format_text('import Blocks from "unterminated //')

    def test_qualification_and_contextual_keywords(self):
        text = ('import Blocks from "../lib 目录//blocks.xdl"\n'
                'module Top(in private: bit, out export: bit) {\n'
                '    inst library = Blocks.Buffer(d = private)\n'
                '    let import = library.q\n'
                '    drive export = import\n}')
        self.assertEqual(format_text(text.replace("Blocks.Buffer", "Blocks . Buffer")), text)
        names = [entry["name"] for entry in symbols("file:///Top.xdl", text)]
        self.assertEqual(names, ["Blocks", "Top", "private", "export", "library", "import"])
