"""Drive the public project CLI in isolation and compare against the real Xumi engine."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from xumi_tools.project import ProjectError, build, resolve

ROOT = Path(__file__).resolve().parents[2]
EXE = Path(os.getenv("XUMI_COMPILER", "target/release/xumi")).resolve()


def package(directory, name, expr):
    directory.mkdir()
    (directory / "package.toml").write_text(f'''schema=1
name="{name}"
version="1.0.0"
[files]
index="library.xum"
model="Gate.xum"
script="tool.py"
[libraries]
cells="index"
[tools]
run="script"
''')
    (directory / "tool.py").write_text("raise RuntimeError('must not execute during build')\n")
    (directory / "library.xum").write_text('library Logic { export Gate from "Gate.xum" }\n')
    (directory / "Gate.xum").write_text(f'module Gate(in d: bit, out q: bit) {{ drive q = {expr} }}\n')


class Extensions(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="extension test ")
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.app = self.work / "app"
        self.app.mkdir()
        self.manifest = self.app / "xumi.toml"
        self.lock = self.app / "xumi.lock"
        self.cache = self.work / "cache"
        self.local = self.work / "my cells"
        self.other = self.work / "external"
        self.private = self.work / "private"
        package(self.local, "acme.logic", "!d")
        package(self.other, "vendor.logic", "d")
        package(self.private, "helper.ip", "d")
        with (self.local / "package.toml").open("a") as f:
            f.write('[dependencies]\n"helper.ip"="../private"\n')
        self.top = self.app / "Top.xum"
        self.top.write_text('''import acme.logic.cells as Local
import vendor.logic.cells as Vendor
module Top(in d: bit, out a: bit, out b: bit) {
    inst left = Local.Gate(d = d)
    inst right = Vendor.Gate(d = d)
    drive a = left.q
    drive b = right.q
}
''')
        (self.app / "short.jsonl").write_text(
            '{"inputs":{"d":0},"expect":{"a":1,"b":0}}\n{"inputs":{"d":1},"expect":{"a":0,"b":1}}\n')
        self.common = 'version=1\ntop="Top"\nsource="Top.xum"\n[tests]\nshort="short.jsonl"\n'
        self.manifest.write_text('extensions=["../my cells","../external"]\n' + self.common)

    def cli(self, *args):
        result = subprocess.run([sys.executable, "-E", "-S", "-m", "xumi_tools", "project",
                                 "app/xumi.toml", "--compiler", EXE, *args], cwd=self.work,
                                text=True, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_same_lock_from_caller_paths_and_manifest(self):
        shutil.copytree(ROOT / "xumi_tools", self.work / "xumi_tools", ignore=shutil.ignore_patterns("__pycache__"))
        result = json.loads(self.cli("--write-lock"))
        self.assertEqual(result["units"]["@root"]["traces"]["short"]["checked"], 2)
        self.assertEqual(set(result["libraries"]), {"acme.logic.cells", "vendor.logic.cells"})
        pinned = json.loads(self.lock.read_text())
        self.assertEqual(result["extensions"], pinned["extensions"])
        self.assertIn("helper.ip", pinned["extensions"]["packages"])
        self.assertNotIn(str(self.work), self.lock.read_text())
        self.manifest.write_text(self.common)
        args = ["--locked", "--extension", "external", "--extension", "my cells"]
        self.assertEqual(json.loads(self.cli("--inputs", *args))["lock"], pinned)
        for emit in ("sv", "v"):
            expected = subprocess.check_output(
                [EXE, "Top.xum", "--emit", emit, "--library", "acme.logic.cells=../my cells/library.xum",
                 "--library", "vendor.logic.cells=../external/library.xum"], cwd=self.app, text=True)
            self.assertEqual(self.cli("--emit", emit, *args), expected)

    def test_aliased_root_and_cli_extra_relocate_together(self):
        self.manifest.write_text('extensions={mine="../absent/../my cells"}\n' + self.common)
        self.top.write_text(self.top.read_text().replace("acme.logic", "mine"))
        first = build(self.manifest, EXE, cache=self.cache, extensions=[self.other], write_lock=True)
        self.assertEqual(first.report["extensions"]["roots"], {"mine": "acme.logic", "vendor.logic": "vendor.logic"})
        self.assertNotIn("acme.logic.cells", first.report["libraries"])
        other = self.work / "moved"
        for d in (self.app, self.local, self.private, self.other):
            shutil.copytree(d, other / d.name)
        moved = build(other / "app/xumi.toml", EXE, cache=self.cache, extensions=[other / self.other.name],
                      locked=True)
        self.assertEqual(moved.artifacts, first.artifacts)
        self.assertEqual(moved.report["units"]["@root"]["state"], "reused")

    def test_repin_tool_only_reuses_compiler_but_model_edit_rebuilds(self):
        first = build(self.manifest, EXE, cache=self.cache, write_lock=True)
        tool = self.private / "tool.py"
        selected = resolve(self.manifest, compiler=EXE)
        tool.write_text("# changed tool\n")
        with self.assertRaises(ProjectError) as stale:
            selected.verify_lock()
        self.assertEqual(stale.exception.code, "E_CHANGED")
        with self.assertRaises(ProjectError) as mismatch:
            build(self.manifest, EXE, cache=self.cache)
        self.assertEqual(mismatch.exception.code, "E_LOCK")
        self.assertIn("tool.py", mismatch.exception.context["changed"])
        new = build(self.manifest, EXE, cache=self.cache, write_lock=True)
        self.assertEqual(new.report["units"]["@root"]["state"], "reused")
        self.assertNotEqual(first.report["extensions"], new.report["extensions"])
        self.assertEqual(first.artifacts, new.artifacts)
        model = self.local / "Gate.xum"
        model.write_text("// moved down\n" + model.read_text())
        edited = build(self.manifest, EXE, cache=self.cache, write_lock=True)
        self.assertEqual(edited.report["units"]["@root"]["state"], "rebuilt")
        self.assertEqual(edited.artifacts, build(self.manifest, EXE).artifacts)

    def test_private_package_not_importable_and_members_must_be_registered(self):
        good = self.top.read_text()
        self.top.write_text(good.replace("vendor.logic", "helper.ip"))
        with self.assertRaisesRegex(ProjectError, "helper.ip.cells"):
            resolve(self.manifest, compiler=EXE)
        self.top.write_text(good)
        index = self.local / "library.xum"
        index.write_text(index.read_text().replace("}", 'private Spare from "Spare.xum" }'))
        (self.local / "Spare.xum").write_text("module Spare(in a: bit, out b: bit) { drive b = a }\n")
        with self.assertRaises(ProjectError) as caught:
            build(self.manifest, EXE, write_lock=True)
        self.assertEqual(caught.exception.code, "E_EXTENSION")
        self.assertIn("Spare.xum", str(caught.exception))
        self.assertFalse(self.lock.exists())

    def test_malformed_duplicate_or_non_root_selection(self):
        for bad in ('"../external"', '["../external","../external"]', '{"bad/key"="../external"}'):
            self.manifest.write_text(f"extensions={bad}\n" + self.common)
            with self.subTest(bad=bad), self.assertRaises(ProjectError) as caught:
                resolve(self.manifest, compiler=EXE)
            self.assertEqual(caught.exception.code, "E_EXTENSION")
        self.manifest.write_text('extensions=["../external"]\n' + self.common +
                                 '[libraries]\n"vendor.logic.cells"="../external/library.xum"\n')
        with self.assertRaisesRegex(ProjectError, "duplicate extension library"):
            resolve(self.manifest, compiler=EXE)
        workspace = shutil.copytree(ROOT / "experiments/logical_project/workspace", self.work / "tree")
        child = workspace / "low/xumi.toml"
        child.write_text('extensions=["../../external"]\n' + child.read_text())
        with self.assertRaisesRegex(ProjectError, "only the root"):
            resolve(workspace / "xumi.toml", compiler=EXE)

    def test_legacy_target_and_extension_have_separate_locks(self):
        from ..stage9b import EXAMPLES
        from ..stage52.fixtures import copy_fixture

        # Retain the original [target] declaration; the newer example uses a matrix.
        target = copy_fixture(EXAMPLES, self.work / "old") / "xumi.toml"
        old = build(target, EXE, write_lock=True)
        old_lock = json.loads(target.with_suffix(".lock").read_text())
        mixed = build(target, EXE, extensions=[self.other], write_lock=True)
        mixed_lock = json.loads(target.with_suffix(".lock").read_text())
        self.assertNotIn("extensions", old_lock)
        self.assertIn("extensions", mixed_lock)
        self.assertEqual(old_lock["target"], mixed_lock["target"])
        self.assertEqual(old.artifacts, mixed.artifacts)
