"""Exercise logical library bindings through the public editor commands."""

import unittest

from xdl_tools.editor.syntax import format_text, symbols
from .test_server import span


class LogicalNames(unittest.TestCase):
    def test_format_and_symbols(self):
        source = ('import   common . math\nimport Trial\n'
                  'import core . // import ignored as hidden\n io   as  Pins\n'
                  'import Old from "../lib 目录//old.xdl"\n'
                  'module Top(in as:bit,out q:bit){\ninst u=math . Buffer(d=as)\ndrive q=u.q\n}')
        expected = ('import common.math\nimport Trial\n'
                    'import core. // import ignored as hidden\nio as Pins\n'
                    'import Old from "../lib 目录//old.xdl"\n'
                    'module Top(in as: bit, out q: bit) {\n    inst u = math.Buffer(d = as)\n'
                    '    drive q = u.q\n}')
        self.assertEqual(format_text(source), expected)
        self.assertEqual(format_text(expected), expected)
        names = symbols("file:///Top.xdl", source)
        self.assertEqual([s["name"] for s in names],
                         ["math", "Trial", "Pins", "Old", "Top", "as", "q", "u"])
        self.assertEqual([s["location"]["range"] for s in names[:4]],
                         [span(0, 18, 22), span(1, 7, 12), span(3, 10, 14), span(4, 7, 10)])
