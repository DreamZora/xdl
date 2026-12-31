"""Offline syntax, budget, source provenance, and publication checks."""
import json
from pathlib import Path
import tempfile
import unittest

from xumi_tools.expand import expand
from xumi_tools.expand.__main__ import build, overrides
from xumi_tools.topology import origin


class ExpansionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.input = self.root/"code.xum.in"
        self.output = self.root/"code.xum"
        self.sidecar = self.root/"code.xum.json"

    def render(self, text, **params):
        self.input.write_text(text)
        return expand(self.input, params, root=self.root)

    def test_nested(self):
        result = self.render("""// ${ignored}
#param N = 1
#for r in 2
#for c in N
#if c + 1 < N
${r * N + c} -> ${r}_${c[+1]}
#else
${r}_${c} end
#end
#end
#end""", N=3)
        self.assertEqual(result.text, "// ${ignored}\n0 -> 0_1\n1 -> 0_2\n0_2 end\n"
                                      "3 -> 1_1\n4 -> 1_2\n1_2 end\n")
        self.assertEqual(result.spans[-1]["coordinate"], [1, 2])
        self.assertEqual(result.spans[-1]["axes"], ["r", "c"])

    def test_guards(self):
        for case, code in (
            ("#for r in 0\na\n#end", "E_STATIC"),
            ("#for r in 2\n${r[+1]}\n#end", "E_INDEX"),
            ("#for r in 2\n${r[-1]}\n#end", "E_INDEX"),
            ("#param S = 1\n${S[-1]}", "E_INDEX"),
            ("#if 1 == 0\n${signal}\n#end", "E_STATIC"),
            ("#if rst == 0\nhello\n#end", "E_STATIC"),
            ("#for i in 1\n#for i in 2\na\n#end\n#end", "E_STATIC"),
            ("#for r in 2\n#end\n${r}", "E_STATIC"),
            ("#if 1\nq\n#end", "E_EXPR"),
            ("#else", "E_TEMPLATE"), ("#if 2 < 3\nv", "E_TEMPLATE"),
            ("#param X=1\n#param X=2", "E_PARAM"),
            ("#for r in 1\n#param N = 2\n#end", "E_PARAM"),
            ("${__import__(x)}", "E_EXPR"), ("${1 ** 31}", "E_EXPR"),
            ("${1 < 2}", "E_EXPR"), ("${True}", "E_STATIC"),
            ("${1 - 2}", "E_STATIC"), ("${2147483647 + 1}", "E_STATIC"),
            ("${a", "E_TEMPLATE"), ("a\u2028b", "E_TEMPLATE"),
            ("#for i in 4097\na\n#end", "E_QUOTA"),
            ("#for i in 4096\n#for j in 4096\n#end\n#end", "E_QUOTA"),
            ("#for i in 4096\n"+"a"*1025+"\n#end", "E_QUOTA"),
            ("".join(f"#for r{i} in 1\n" for i in range(9))+"a\n"+"#end\n"*9, "E_QUOTA"),
        ):
            with self.subTest(case=case[:40]), self.assertRaisesRegex(ValueError, code):
                self.render(case)

    def test_no_implicit_bindings(self):
        with self.assertRaisesRegex(ValueError, "E_PARAM"):
            self.render("v", X=1)
        for value in (0.5, -1, True, "v"):
            with self.assertRaisesRegex(ValueError, "E_STATIC"):
                self.render("#param N=4\nv", N=value)
        for bad in (["N=2", "N=3"], ["N=foo"], ["=0"], ["N=-2"]):
            with self.assertRaisesRegex(ValueError, "E_PARAM"):
                overrides(bad)

    def test_safe_rebuild(self):
        self.input.write_text("#param N=1\n#for i in N\nv_${i}\n#end\n")
        def emit(n, check=False):
            return build(self.input, self.output, {"N": n}, root=self.root, check=check)

        emit(2)
        emit(2, True)
        site = origin(self.output, 2, root=self.root)
        self.assertEqual((site["template"], site["line"], site["coordinate"]),
                         (self.input.name, 3, [1]))
        for n in (0, 4100):
            with self.assertRaises(ValueError):
                emit(n)
            emit(2, True)
        with self.assertRaisesRegex(ValueError, "E_STALE"):
            emit(3, True)
        emit(3)
        changed = json.loads(self.sidecar.read_text())
        changed["spans"][1]["coordinate"] = [4]
        self.sidecar.write_text(json.dumps(changed))
        with self.assertRaisesRegex(ValueError, "E_STALE"):
            emit(3, True)
        emit(3)
        self.input.write_text("new")
        with self.assertRaisesRegex(ValueError, "E_STALE"):
            origin(self.output, 1, root=self.root)
        self.output.write_text("manual")
        with self.assertRaisesRegex(ValueError, "E_OUTPUT"):
            build(self.input, self.output, {}, root=self.root)
        self.assertEqual(self.output.read_text(), "manual")

    def test_reject_symlink(self):
        self.input.write_text("source")
        self.output.symlink_to(self.root/"missing")
        with self.assertRaisesRegex(ValueError, "E_OUTPUT"):
            build(self.input, self.output, {}, root=self.root)
