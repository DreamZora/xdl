from pathlib import Path
from types import SimpleNamespace
import unittest

from xumi_tools.editor.navigation import Site, instance_type
from xumi_tools.editor.rename import _guard_unchecked
from xumi_tools.editor.syntax import _tokens


def sites(text):
    return [Site(Path("Top.xum"), r, c, word) for word, r, c in _tokens(text.splitlines())]


class Generated(unittest.TestCase):
    def test_qualified_template_has_one_site(self):
        tokens = sites("inst u[r][c] = A // .Other\n . Cell(d=x)")
        self.assertEqual(instance_type(tokens, 1), (2, tokens[9], tokens[11]))
        plain = sites("inst v = Leaf(a=x)")
        self.assertEqual(instance_type(plain, 1), (0, None, plain[3]))

    def test_malformed_template_never_falls_through(self):
        for text in ("inst u[ = A.Cell()", "inst u = A.", "inst u[i] =", "inst u[i] Leaf()"):
            with self.assertRaises(ValueError):
                instance_type(sites(text), 1)

    def test_guard_checks_unbound_calls_only(self):
        tokens = sites("import inst.pkg as A module Top(){ inst u[i] = A.Cell() "
                       "if 0 == 1 {inst w[k] = B.Other()} }")
        top = tokens[0].path
        alias, module = tokens[5], Site(Path("Cell.xum"), 0, 7, "Cell")
        bound = {t: alias if t.name == "A" else module for t in tokens if t.name in {"A", "Cell"}}
        index = SimpleNamespace(files={top: {"kind": "module"}}, tokens={top: tokens}, targets=bound,
                                roles={alias: "alias", module: "module"})
        for target, name in ((module, "Other"), (alias, "B")):
            _guard_unchecked(index, target, target.name)
            with self.assertRaisesRegex(ValueError, "unchecked"):
                _guard_unchecked(index, target, name)
