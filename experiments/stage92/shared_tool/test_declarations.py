"""Use the real front end at both the isolated and the consumer boundary."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from .__main__ import build
from .mapping import origin

COMPILER = Path("target/release/xumi").resolve()


class SharedTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        shutil.copytree(Path(__file__).parent / "examples", self.root, dirs_exist_ok=True)
        self.lib = self.root / "lib"
        self.word = self.lib / "demo/word.xumd"
        self.choose = self.lib / "demo/choose.xumd"
        self.input = self.root / "Select.xum.in"
        self.output = self.root / "out" / "Select.xum"
        self.mapping = self.output.with_suffix(".xum.json")
        self.template = self.input.read_text()

    def publish(self, **options):
        args = dict(compiler=COMPILER, library_roots=[self.lib], root=self.root) | options
        return build(self.input, self.output, {}, **args)

    def test_no_implicit_search(self):
        shutil.copytree(self.lib / "demo", self.root / "demo")
        for roots, message in [([], "E_IMPORT"), ([self.lib, self.root], "E_LIBRARY"),
                               ([self.lib, self.lib], "E_LIBRARY"), ([self.word], "E_LIBRARY")]:
            with self.assertRaisesRegex(ValueError, message):
                self.publish(library_roots=roots)
        with self.assertRaisesRegex(ValueError, "require --compiler"):
            self.publish(compiler=None)
        self.assertFalse(self.output.exists())

    def test_missing_second_key_points_to_its_consumer(self):
        self.choose.unlink()
        with self.assertRaisesRegex(ValueError, "Select.xum.in:5: E_IMPORT: demo.choose"):
            self.publish()

    def test_keys_and_repetition(self):
        for directive in ["#use demo.word[W,W]", "#use demo.word\n#use demo.word",
                          "#use ../lib", "#use demo..word", "#use demo.word[W=8]",
                          "#for i in 2\n#use demo.word\n#end", "#if 1 == 0\n#use demo.word\n#end"]:
            self.input.write_text(self.template.replace("#use demo.word[W]", directive))
            with self.subTest(directive), self.assertRaisesRegex(ValueError, "E_SHARE|E_DUP"):
                self.publish()
        self.assertFalse(self.output.exists())

    def test_symlink_escape(self):
        external = self.root / "other.xumd"
        self.word.rename(external)
        self.word.symlink_to(external)
        with self.assertRaisesRegex(ValueError, "E_SHARE"):
            self.publish()

    @unittest.skipUnless(COMPILER.is_file(), "build release xumi for source-map checks")
    def test_substituted_paths_and_corrupt_origin(self):
        self.publish()
        original = self.mapping.read_bytes()
        report = json.loads(original)
        report["spans"][3]["use"] = 999
        self.mapping.write_text(json.dumps(report))
        for check in (lambda: origin(self.output, 4, root=self.root), self.publish):
            with self.assertRaisesRegex(ValueError, "E_STALE"):
                check()
        self.mapping.write_bytes(original)
        outside = self.root / "other.xumd"
        self.word.rename(outside)
        self.word.symlink_to(outside)
        with self.assertRaisesRegex(ValueError, "E_STALE"):
            origin(self.output, 6, root=self.root)

    @unittest.skipUnless(COMPILER.is_file(), "build release xumi for long native names")
    def test_native_names_are_not_template_axes(self):
        width, word = "P" * 64, "T" * 64
        for path in (self.word, self.choose, self.input):
            text = path.read_text().replace("Word", word).replace("W", width)
            path.write_text(text)
        result = self.publish()
        self.assertIn("struct " + word, result.text)
        self.assertIn("uint[" + width + "]", result.text)

    def test_declarations_only(self):
        genuine = self.word.read_text()
        for extra in ["#use demo.choose", "drive q = a", "sync rising(clk) {}",
                      "module A() {}", "const I = 1", "}", "reg q:bit = 0"]:
            self.word.write_text(genuine + extra)
            with self.subTest(extra), self.assertRaisesRegex(ValueError, r"word.xumd:2: E_SHARE"):
                self.publish()
        self.word.write_text("// empty\n")
        with self.assertRaisesRegex(ValueError, "no declarations"):
            self.publish()
        self.word.write_text("x" * 4097)
        with self.assertRaisesRegex(ValueError, "E_QUOTA"):
            self.publish()

    def test_duplicate_names(self):
        self.choose.write_text(self.word.read_text())
        with self.assertRaisesRegex(ValueError, "choose.xumd:1: E_DUP: Word.*word.xumd:1"):
            self.publish()

    @unittest.skipUnless(COMPILER.is_file(), "build release xumi for publication checks")
    def test_materialize_and_recheck(self):
        self.word.write_text(self.word.read_text() +
                             "    enum Mode { Idle, Busy }\n    interface Link { out data:uint[W] }\n")
        result = self.publish()
        self.assertNotIn("#use", result.text)
        self.assertEqual(result, self.publish(check=True))
        self.assertEqual(origin(self.output, 4, root=self.root)["template"], "lib/demo/word.xumd")
        item = origin(self.output, 8, root=self.root)
        self.assertEqual((item["line"], item["use"]), (2, 5))
        self.assertEqual(json.loads(self.mapping.read_bytes())["root_template"], self.input.name)
        self.choose.write_text(self.choose.read_text().replace("fresh : old", "old : fresh"))
        with self.assertRaisesRegex(ValueError, "E_STALE"):
            origin(self.output, 4, root=self.root)
        with self.assertRaisesRegex(ValueError, "E_STALE"):
            self.publish(check=True)
        self.publish()
        self.input.write_text(result.text)
        self.publish()
        self.assertNotIn("declarations", json.loads(self.mapping.read_bytes()))
        self.input.write_text(self.template)
        self.publish()
        self.output.write_text("// user text")
        with self.assertRaisesRegex(ValueError, "E_OUTPUT"):
            self.publish()

    @unittest.skipUnless(COMPILER.is_file(), "build release xumi for compiler diagnostics")
    def test_no_capture_and_no_partial_replacement(self):
        self.publish()
        original = self.output.read_bytes(), self.mapping.read_bytes()
        for text, error in [
            (self.template.replace("word[W]", "word"), "word.xumd:1: E_SHARE"),
            (self.template.replace("word[W]", "word[WIDTH]"), "E_SHARE: unknown parameter"),
            (self.template.replace("#use demo.word[W]", self.word.read_text().rstrip()),
             "choose.xumd:1 from Select.xum.in:5"),
        ]:
            self.input.write_text(text)
            with self.subTest(text), self.assertRaisesRegex(ValueError, error):
                self.publish()
        self.input.write_text(self.template)
        self.choose.write_text(self.choose.read_text().replace("return enable", "return typo"))
        with self.assertRaisesRegex(ValueError, "choose.xumd:2 from Select.xum.in:5"):
            self.publish()
        self.assertEqual((self.output.read_bytes(), self.mapping.read_bytes()), original)

    def test_source_modified_during_compilation(self):
        def mutate(*args):
            self.word.write_text("// changed")
        with patch("experiments.stage92.shared_tool.__main__.validate", side_effect=mutate):
            with self.assertRaisesRegex(ValueError, "E_STALE"):
                self.publish()
        self.assertFalse(self.output.exists())
        self.assertFalse(self.mapping.exists())

    @unittest.skipUnless(COMPILER.is_file(), "build release xumi for CLI")
    def test_cli_and_module_import(self):
        self.input.write_text("import std.numeric\n" + self.template.replace(
            "    drive", "    inst v = numeric.narrow[W=W,N=W](data_in=a.data)\n    drive"))
        args = [sys.executable, "-m", "experiments.stage92.shared_tool", self.input, "-o", self.output,
                "--root", self.root, "--compiler", COMPILER, "--library-root", self.lib,
                "--library-root", "stdlib"]
        for flags in [[], ["--check"]]:
            proc = subprocess.run(args + flags, text=True, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(json.loads(proc.stdout)["checked"], bool(flags))
            self.assertIn("N_UNVERIFIED_PARAMS", proc.stderr)
