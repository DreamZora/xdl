"""The installed template and source-map tools must work without experimental code."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from xumi_tools.expand import expand
from xumi_tools.expand.__main__ import build
from xumi_tools.topology import origin

from .__main__ import build as experiment

COMPILER = Path("target/release/xumi").resolve()
EXAMPLES = Path(__file__).parent / "examples"


class Boundary(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.template = self.root / "Boundary.xum.in"
        self.out = self.root / "Boundary.xum"
        self.sidecar = self.out.with_suffix(".xum.json")
        self.plain = "module Boundary(in a: bit, out q: bit) {\n    drive q = a\n}\n"

    def test_unknown_directive_even_inside_inactive_branch(self):
        for line in ["#use demo.word", "#use\tdemo.word", "#if 1 == 0\n#use demo.word\n#end"]:
            self.template.write_text(self.plain.replace("    drive", line + "\n    drive"))
            with self.subTest(line), self.assertRaisesRegex(ValueError, "E_TEMPLATE: unsupported directive"):
                expand(self.template, root=self.root)
        self.template.write_text("// #use demo.word\n" + self.plain)
        self.assertEqual(expand(self.template, root=self.root).text, self.template.read_text())

    @unittest.skipUnless(COMPILER.is_file(), "build the release compiler")
    def test_present_fragment_cannot_enable_any_official_entry(self):
        shutil.copytree(EXAMPLES / "lib", self.root / "lib")
        self.template.write_text(self.plain.replace("    drive", "    #use demo.word[W]\n    drive")
                                 .replace("Boundary(", "Boundary[W:pos=8]("))
        compiler_args = ["--library-root", self.root / "lib"]
        for entry in (["xumi_tools", "expand"], ["xumi_tools.expand"]):
            cmd = [sys.executable, "-m", *entry, self.template, "--root", self.root,
                   "-o", self.out, "--compiler", COMPILER, *compiler_args]
            proc = subprocess.run(cmd, text=True, capture_output=True)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("Boundary.xum.in:2: E_TEMPLATE", proc.stderr)
            self.assertFalse(self.out.exists())
            self.assertFalse(self.sidecar.exists())
        self.out.write_bytes(self.template.read_bytes())
        for mode in (["--emit", "sv"], ["--sim", "-"]):
            proc = subprocess.run([COMPILER, self.out, *compiler_args, *mode],
                                  text=True, input="", capture_output=True)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("Boundary.xum:2:5: E_SYNTAX", proc.stderr)

    @unittest.skipUnless(COMPILER.is_file(), "build the release compiler")
    def test_experimental_pair_cannot_be_misread_or_overwritten(self):
        shutil.copytree(EXAMPLES, self.root, dirs_exist_ok=True)
        self.template = self.root / "Select.xum.in"
        self.out = self.root / "Select.xum"
        self.sidecar = self.out.with_suffix(".xum.json")
        experiment(self.template, self.out, {}, root=self.root, library_roots=[self.root / "lib"],
                   compiler=COMPILER)
        pair = self.out.read_bytes(), self.sidecar.read_bytes()
        with self.assertRaisesRegex(ValueError, "E_ORIGIN"):
            origin(self.out, 6, root=self.root)
        cmd = [sys.executable, "-m", "experiments.stage92.shared_tool.origin",
               self.out, "6", "--root", self.root]
        result = json.loads(subprocess.check_output(cmd))
        self.assertEqual((result["template"], result["line"], result["use"]),
                         ("lib/demo/choose.xumd", 2, 5))
        self.template.write_bytes(pair[0])
        with self.assertRaisesRegex(ValueError, "E_OUTPUT"):
            build(self.template, self.out, {}, root=self.root)
        self.assertEqual((self.out.read_bytes(), self.sidecar.read_bytes()), pair)

    @unittest.skipUnless(COMPILER.is_file(), "build the release compiler")
    def test_plain_import_and_check_without_experiments(self):
        # Use only the installed Python package, with no project checkout on sys.path.
        shutil.copytree("xumi_tools", self.root / "xumi_tools",
                        ignore=shutil.ignore_patterns("__pycache__"))
        self.template.write_text("""#param N=1
import std.numeric
module Boundary(in a:uint[26], out q:uint[8]) {
#if N == 1
    inst v=numeric.narrow[W=26,N=8](data_in=a)
    drive q=v.saturated
#end
}
""")
        args = [sys.executable, "-ES", "-m", "xumi_tools"]
        cmd = [*args, "expand", self.template, "-o", self.out, "--compiler", COMPILER,
               "--library-root", Path("stdlib").resolve()]
        for flags in ([], ["--check"]):
            proc = subprocess.run(cmd + flags, cwd=self.root, text=True, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(json.loads(proc.stdout)["checked"], bool(flags))
            self.assertIn("N_UNVERIFIED_PARAMS", proc.stderr)
        report = json.loads(self.sidecar.read_bytes())
        self.assertEqual(list(report["templates"]), [self.template.name])
        result = json.loads(subprocess.check_output([*args, "topology", self.out, "3"], cwd=self.root))
        self.assertEqual((result["template"], result["line"]), (self.template.name, 5))
