import json
import os
from pathlib import Path
from shutil import copytree
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from xumi_tools.extensions import resolve

ROOT = Path(__file__).resolve().parents[2]


class Packages(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.work = self.root / "project a"
        self.work.mkdir()
        self.leaf = self.package("private.ops")
        self.parent = self.package("local.logic", ["private.ops"])
        self.other = self.package("other.logic", ["private.ops"])

    def package(self, name, dependencies=()):
        directory = self.work / name
        directory.mkdir()
        (directory / "src.xum").write_text('library L { export Foo from "Foo.xum" }\n')
        (directory / "Foo.xum").write_text('module Foo(in a: bit, out b: bit) { drive b = a }\n')
        (directory / "task.py").write_text(
            'import sys, json\nfrom pathlib import Path\n'
            'Path("ran").write_text(json.dumps(sys.argv[1:]))\n')
        (directory / "package.toml").write_text(
            f'schema=1\nname="{name}"\nversion="1.0.0"\n'
            '[files]\nindex="src.xum"\nmember="Foo.xum"\ncode="task.py"\n'
            '[libraries]\nlogic="index"\n[tools]\nprobe="code"\n[dependencies]\n'
            + "".join(f'"{d}"="../{d}"\n' for d in dependencies))
        return directory

    def test_move_order_diamond_and_private_inputs(self):
        packages = [self.parent, self.other]
        selection = resolve(packages, base=self.work)
        self.assertEqual(len(selection.files), 12)
        self.assertEqual(set(selection.libraries), {"local.logic.logic", "other.logic.logic"})
        self.assertEqual(set(selection.packages), {"local.logic", "other.logic"})
        self.assertEqual(selection.lock(), resolve(reversed(packages), base=self.work).lock())
        moved = copytree(self.work, self.root / "搬迁")
        new = [p.name for p in packages]
        self.assertEqual(selection.lock(), resolve(new, base=moved).lock())
        (moved / self.leaf.name / "Foo.xum").write_text("changed")
        self.assertNotEqual(selection.lock(), resolve(new, base=moved).lock())
        self.assertNotIn(str(self.work), json.dumps(selection.lock()))

    def test_directory_arguments_and_dependency_paths_follow_source_root_rules(self):
        decoy = self.root / "other"
        decoy.mkdir()
        (self.work / "link").symlink_to(decoy, target_is_directory=True)
        (self.parent / "link").symlink_to(decoy, target_is_directory=True)
        path = self.parent / "package.toml"
        path.write_text(path.read_text().replace("../private.ops", "link/../../private.ops"))
        expected = resolve([self.parent], base=self.work)
        self.assertEqual(expected.closure["private.ops"].directory, self.leaf)
        self.assertEqual(expected.lock(), resolve(["link/../local.logic"], base=self.work).lock())

    def test_alias_and_repeated_identifiers(self):
        aliased = resolve([self.parent], base=self.work, aliases={self.parent: "acme"})
        self.assertEqual(aliased.libraries, {"acme.logic": self.parent / "src.xum"})
        bad = [[self.parent, self.parent], [self.parent, copytree(self.parent, self.work / "B")]]
        for roots in bad:
            with self.assertRaisesRegex(ValueError, "duplicate|conflicting"):
                resolve(roots, base=self.work)
        with self.assertRaisesRegex(ValueError, "alias"):
            resolve([self.parent, self.other], base=self.work, aliases={self.parent: self.other.name})

    def test_explicit_graph_failures(self):
        path = self.leaf / "package.toml"
        original = path.read_text()
        for bad in [
            original + '"local.logic"="../local.logic"\n',
            original + '"unknown"="../other.logic"\n',
            original.replace("1.0.0", "1.*"),
            original.replace("schema=1", "schema=true"),
            original.replace("schema=1", "schema=2"),
            original.replace("schema=1", "schema=1\nscript='task.py'"),
            original.replace("src.xum", "../other.logic/src.xum"),
            original.replace('probe="code"', 'probe="member"'),
            original.replace('logic="index"', 'logic="missing"'),
            original.replace("src.xum", "absent.xum"),
            original + "[tools]\n",
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                path.write_text(bad)
                resolve([self.parent], base=self.work)
        path.write_text(original)
        self.assertIn("private.ops", resolve([self.parent], base=self.work).closure)

    def test_no_indirect_file_or_implicit_manifest(self):
        member = self.parent / "Foo.xum"
        member.unlink()
        member.symlink_to(self.other / "Foo.xum")
        with self.assertRaisesRegex(ValueError, "indirect"):
            resolve([self.parent], base=self.work)
        with self.assertRaisesRegex(ValueError, "manifest"):
            resolve([self.work], base=self.work)

    def test_same_physical_file_cannot_belong_to_two_packages(self):
        member = self.parent / "Foo.xum"
        member.unlink()
        member.hardlink_to(self.leaf / "Foo.xum")
        with self.assertRaisesRegex(ValueError, "duplicate package input"):
            resolve([self.parent], base=self.work)

    def cli(self, code, *args):
        env = dict(os.environ, PYTHONPATH=str(ROOT))
        proc = subprocess.run([sys.executable, "-m", "xumi_tools", "extensions",
                               "--extension", self.parent.name, *args],
                              env=env, cwd=self.work, capture_output=True, text=True, timeout=20)
        self.assertEqual(proc.returncode, code, proc.stderr)
        return proc

    def test_inspection_lock_and_invocation_are_separate(self):
        flag = self.work / "ran"
        saved = self.cli(0, "--write-lock", "lock.json").stdout
        self.assertEqual(saved, self.cli(0, "--locked", "lock.json").stdout)
        self.cli(2, "--write-lock", "lock.json")
        self.cli(2, "--run", "private.ops:probe")
        self.cli(2, "--run", "local.logic:missing")
        self.assertFalse(flag.exists())
        args = ["--locked", "lock.json", "--run", "local.logic:probe", "--"]
        values = ["--input", "x y", "$(echo oops)", "--extension", "elsewhere"]
        self.cli(0, *args, *values)
        self.assertEqual(json.loads(flag.read_text()), values)
        flag.unlink()
        (self.leaf / "Foo.xum").write_text("changed after lock")
        self.assertIn("changed extension lock", self.cli(2, *args).stderr)
        self.assertFalse(flag.exists())

    def test_reject_adapter_mutation(self):
        (self.parent / "task.py").write_text(
            'from pathlib import Path\nPath(__file__).with_name("Foo.xum").write_text("bad")\n')
        self.assertIn("changed while running", self.cli(2, "--run", "local.logic:probe").stderr)
