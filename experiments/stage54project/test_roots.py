"""Use real per-package discovery, linking, relocation and cache recovery."""
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest

from xumi_tools.project import ProjectError, build, resolve

EXE = Path(os.getenv("XUMI_COMPILER", "target/release/xumi")).resolve()
WORKSPACE = Path(__file__).resolve().parents[1] / "logical_project/workspace"


class Roots(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="xumi workspace ")
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.project = shutil.copytree(WORKSPACE, self.work / "project")
        self.manifest = self.project / "xumi.toml"
        self.low = self.project / "low/xumi.toml"
        self.high = self.project / "high/xumi.toml"
        self.lock = self.project / "xumi.lock"
        self.cache = self.work / "cache"
        self.first = self.project / "source roots"
        self.other = self.work / "generated"
        self.other.mkdir()
        shutil.copytree(self.project / "lib", self.first / "common")
        shutil.copytree(self.project / "normal", self.first / "basic")
        self.roots = 'library_roots=["../source roots","../../generated"]\n'
        for unit in (self.low, self.high):
            body, _, _ = unit.read_text().partition("[libraries]")
            unit.write_text(self.roots + body)

    def test_transitive_ownership_relocation_and_legacy_lock(self):
        legacy = build(WORKSPACE / "xumi.toml", EXE, locked=True)
        first = build(self.manifest, EXE, cache=self.cache, write_lock=True)
        self.assertEqual(legacy.artifacts["signature"], first.artifacts["signature"])
        lock = json.loads(self.lock.read_bytes())
        self.assertNotIn("library_roots", lock)
        for pkg in lock["packages"].values():
            self.assertEqual(pkg["library_roots"], ["../generated", "source roots"])
            self.assertEqual(pkg["libraries"]["basic.ops"]["path"], "source roots/basic/ops.xum")
            self.assertIn("source roots/common/Leaf.xum", pkg["imports"])
        relocated = self.work / "other"
        shutil.copytree(self.project, relocated / "project")
        (relocated / "generated").mkdir()
        moved = build(relocated / "project/xumi.toml", EXE, cache=self.cache)
        self.assertEqual(moved.artifacts, first.artifacts)
        self.assertEqual({v["state"] for v in moved.report["units"].values()}, {"reused"})

    def test_new_candidate_rejected_even_on_cache_hit(self):
        first = build(self.manifest, EXE, cache=self.cache, write_lock=True)
        lock = self.lock.read_bytes()
        candidate = shutil.copytree(self.project / "alternate", self.other / "basic")
        with self.assertRaises(ProjectError) as error:
            build(self.manifest, EXE, cache=self.cache, write_lock=True)
        self.assertEqual(error.exception.code, "E_LIBRARY")
        self.assertIn("basic.ops", str(error.exception))
        self.assertEqual(self.lock.read_bytes(), lock)
        candidate.rename(self.other / "inactive")
        restored = build(self.manifest, EXE, cache=self.cache)
        self.assertEqual(first.artifacts, restored.artifacts)
        self.assertEqual(restored.artifacts, build(self.manifest, EXE).artifacts)
        self.assertEqual({v["state"] for v in restored.report["units"].values()}, {"reused"})

    def test_exact_key_wins_without_importing_a_sibling_mapping(self):
        shutil.copytree(self.project / "alternate", self.other / "basic")
        for unit in (self.low, self.high):
            unit.write_text(unit.read_text() + '[libraries]\n"basic.ops"="../normal/ops.xum"\n')
        selected = build(self.manifest, EXE, write_lock=True)
        self.assertEqual(selected.report["libraries"]["basic.ops"], "normal/ops.xum")
        self.low.write_text(self.low.read_text().replace(self.roots, ""))
        with self.assertRaisesRegex(ProjectError, "common.math"):
            build(self.manifest, EXE, write_lock=True)

    def test_cross_package_disagreement_is_not_flattened(self):
        shutil.copytree(self.project / "alternate", self.other / "basic")
        self.high.write_text(self.high.read_text().replace(self.roots, 'library_roots=["../source roots"]\n'))
        self.low.write_text(self.low.read_text() + '[libraries]\n"basic.ops"="../../generated/basic/ops.xum"\n')
        with self.assertRaisesRegex(ProjectError, "conflicting library basic.ops"):
            resolve(self.manifest, compiler=EXE)

    def test_cancelled_directory_is_lexical_even_if_it_is_a_link(self):
        first = build(self.manifest, EXE, write_lock=True)
        (self.project / "empty").mkdir()
        (self.project / "alias").symlink_to(self.low.parent, target_is_directory=True)
        for unit, name in [(self.low, "empty"), (self.high, "alias")]:
            unit.write_text(unit.read_text().replace("../source roots", f"../{name}/../source roots"))
        edited = build(self.manifest, EXE, write_lock=True)
        self.assertEqual(edited.artifacts, first.artifacts)

    def test_malformed_roots(self):
        for raw in ('"foo"', '[false]', '[""]', '["/"]', '["Lower.xum"]', '["missing"]'):
            with self.subTest(raw=raw), self.assertRaises(ProjectError):
                old = (WORKSPACE / "low/xumi.toml").read_text()
                self.low.write_text(f'library_roots={raw}\n{old}')
                resolve(self.manifest)
