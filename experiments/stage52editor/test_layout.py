from pathlib import Path
import unittest

from xumi_tools.editor.server import formatting
from xumi_tools.editor.syntax import TOKEN, format_text
from xumi_tools.editor.text import position


PUBLIC = Path(__file__).resolve().parents[1] / "stage52public"
FUNCTION = """module Pick(in a:uint[3],in b:uint[3],out y:uint[3]){
fn greater(a:uint[3],b:uint[3])->uint[3]{// -> 例
let side=a>b
return side?a:b
}
drive y=greater(a,b)
}
"""


class Layout(unittest.TestCase):
    def test_atomic_arrow_and_preserved_comment(self):
        for raw in [FUNCTION, FUNCTION.replace("\n", "\r\n")]:
            actual = format_text(raw)
            self.assertEqual(actual.splitlines()[1],
                             "    fn greater(a: uint[3], b: uint[3]) -> uint[3] { // -> 例")
            self.assertEqual(TOKEN.findall(actual), TOKEN.findall(raw))
            self.assertEqual(format_text(actual), actual)
            self.assertEqual(actual.count("\r\n"), raw.count("\r\n"))
        # Do not turn two separate tokens into a valid declaration.
        broken = FUNCTION.replace(")->", ") - >")
        self.assertIn(") - > ", format_text(broken))

    def test_selection_keeps_complete_arrow(self):
        opts = dict(tabSize=2, insertSpaces=True)
        start = FUNCTION.splitlines()[1].index(">")
        edit, = formatting(FUNCTION, opts, dict(start=position(1, start), end=position(1, start+1)))
        self.assertEqual(edit["newText"], "  fn greater(a: uint[3], b: uint[3]) -> uint[3] { // -> 例")

    def test_modern_modules(self):
        for source in ("ClaimSet", "PatchRange"):
            original = (PUBLIC / f"{source}.xum").read_text()
            formatted = format_text(original)
            self.assertEqual(formatted, original)
            self.assertEqual(format_text(formatted), formatted)
            self.assertEqual(TOKEN.findall(formatted), TOKEN.findall(original))
            self.assertIn("for i in N {", formatted)
            self.assertIn("} else {", formatted)
