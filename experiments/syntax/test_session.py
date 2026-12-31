import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from .project import Project
from .session import request
from .test_instances import PAIR, LANE, COUNTER
from .verify_rtl import ROOT


class SessionTests(unittest.TestCase):
    def test_live_edits(self):
        with TemporaryDirectory() as tmp:
            top = Path(tmp) / "top.xum"
            leaf = Path(tmp) / "leaf.xum"
            top.write_text("module M(in a: bit, out y: bit) { inst u = L(x = a) drive y = u.q }")
            text = "module L(in x: bit, out q: bit) { drive q = x }"
            leaf.write_text(text)
            project = Project()

            def run():
                return request(project, top, [leaf], '{"emit":"rtl"}')

            old = run()
            self.assertEqual(old["rebuilt"], ("L", "M"))
            self.assertEqual(run()["reused"], ("L", "M"))
            leaf.write_text(text.replace("= x", "= 2"))
            with self.assertRaisesRegex(ValueError, "E_RANGE"):
                run()
            leaf.write_text(text.replace("= x", "= 1"))
            new = run()
            self.assertNotEqual(old["rtl"], new["rtl"])
            self.assertEqual(new["rebuilt"], ("L", "M"))
            self.assertEqual(new["rtl"], Project().build_files(top, [leaf]).rtl())

    def test_cli_continues_after_error(self):
        result = subprocess.run(
            [sys.executable, "-m", "experiments.syntax.session", PAIR, "--lib", LANE, "--lib", COUNTER],
            cwd=ROOT, text=True, capture_output=True, timeout=10,
            input='{}\n{"params":{"W":33}}\n{"emit":"ir"}\n{"emit":"signature"}\n',
        )
        self.assertEqual(result.returncode, 1)
        first, error, fixed, sig = map(json.loads, result.stdout.splitlines())
        self.assertEqual(len(first["rebuilt"]), 5)
        self.assertFalse(error["ok"])
        self.assertIn("E_CONSTRAINT", error["error"])
        self.assertEqual(fixed["reused"], first["rebuilt"])
        self.assertEqual(fixed["ir"]["top"], "Pair")
        self.assertEqual(sig["signature"]["parameters"], {"W": 8})
