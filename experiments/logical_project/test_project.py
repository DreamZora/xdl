"""Use the real source inventory and compiler on relocatable copies."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from xumi_tools.project import ProjectError, build, resolve

COMPILER = Path(os.getenv("XUMI_COMPILER", "target/release/xumi")).resolve()
WORKSPACE = Path(__file__).parent.resolve() / "workspace"
REFERENCE = WORKSPACE.parents[2] / "examples/stage10"


class WorkspaceCase(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.root = shutil.copytree(WORKSPACE, self.work / "copied project")
        self.path = self.root / "xumi.toml"
        self.cache = self.work / "cache"
        self.low = self.root / "low/xumi.toml"
        self.high = self.root / "high/xumi.toml"
        self.lock = self.root / "xumi.lock"

    def cli(self, tool, *args, failure=None):
        result = subprocess.run([sys.executable, "-m", f"xumi_tools.{tool}", *args, "--compiler", COMPILER],
                                capture_output=True, timeout=180)
        if failure:
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(json.loads(result.stderr)["code"], failure, result.stderr)
            self.assertFalse(result.stdout)
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def switch(self):
        for path in (self.low, self.high):
            path.write_text(path.read_text().replace("../normal/", "../alternate/"))


class Projects(WorkspaceCase):
    def test_actual_bindings_and_hot_relocation(self):
        original = build(WORKSPACE / "xumi.toml", COMPILER, locked=True, cache=self.cache)
        moved = build(self.path, COMPILER, cache=self.cache)
        self.assertEqual(moved.artifacts, original.artifacts)
        self.assertEqual(moved.report["bindings"], original.report["bindings"])
        units = moved.report["units"]
        self.assertEqual({unit["state"] for unit in units.values()}, {"reused"})
        self.assertEqual(len(moved.report["bindings"]), 4)
        self.assertEqual({edge["local"] for edge in moved.report["bindings"]
                          if edge["key"] == "common.math"}, {"math", "Calc"})
        self.assertEqual(units["@root"]["unused_members"], ["lib/Spare.xum"])
        sources = self.cli("project", self.path, "--inputs", "--locked")
        self.assertEqual(sources["lock"], json.loads(self.lock.read_bytes()))
        self.assertNotIn(str(self.work), json.dumps(sources))
        for name in ("low", "high"):
            record = sources["inputs"][name]
            self.assertTrue(record["libraries"]["basic.ops"]["used"])
            self.assertEqual(record["imports"]["lib/Leaf.xum"]["key"], "common.math")
        independent = build(self.path, COMPILER, unit="low", cache=self.cache)
        self.assertEqual(set(independent.report["units"]), {"low"})
        self.assertNotIn("common.pack", independent.report["libraries"])

    def test_missing_binding_is_not_borrowed(self):
        for missing in ["common.math", "basic.ops"]:
            lines = (WORKSPACE / "low/xumi.toml").read_text().splitlines()
            self.low.write_text("\n".join(line for line in lines if missing not in line))
            with self.assertRaises(ProjectError) as caught:
                build(self.path, COMPILER, write_lock=True)
            self.assertEqual(caught.exception.code, "E_IMPORT")
            self.assertIn(missing, str(caught.exception))
            self.assertEqual(self.lock.read_bytes(), (WORKSPACE / "xumi.lock").read_bytes())

    def test_inconsistent_key_and_same_file_alias(self):
        self.low.write_text(self.low.read_text().replace("normal/", "alternate/"))
        self.cli("project", self.path, "--write-lock", failure="E_LIBRARY")
        self.low.write_text((WORKSPACE / "low/xumi.toml").read_text().replace("common.math", "other.math"))
        self.change("low/Lower.xum", "common.math", "other.math")
        self.cli("project", self.path, "--write-lock", failure="E_LIBRARY")

    def change(self, name, before, after):
        path = self.root / name
        path.write_text(path.read_text().replace(before, after))

    def test_switch_stale_lock_and_recovery(self):
        old = build(self.path, COMPILER, cache=self.cache)
        self.switch()
        self.cli("project", self.path, "--locked", failure="E_LOCK")
        other = build(self.path, COMPILER, write_lock=True, cache=self.cache)
        self.assertEqual(old.artifacts["signature"], other.artifacts["signature"])
        self.assertNotEqual(old.artifacts["ir"], other.artifacts["ir"])
        self.assertEqual(other.artifacts, build(self.path, COMPILER).artifacts)
        self.assertEqual(other.report["libraries"]["basic.ops"], "alternate/ops.xum")
        for name in ("low", "high"):
            shutil.copyfile(WORKSPACE / name / "xumi.toml", self.root / name / "xumi.toml")
        restored = build(self.path, COMPILER, write_lock=True, cache=self.cache)
        self.assertEqual(restored.artifacts, old.artifacts)
        self.assertEqual({v["state"] for v in restored.report["units"].values()}, {"reused"})
        self.assertEqual(self.lock.read_bytes(), (WORKSPACE / "xumi.lock").read_bytes())

    def test_mixed_relative_and_logical(self):
        self.change("PipeAdd.xum", "import common.pack as Pack", 'import Pack from "lib/pack.xum"')
        built = build(self.path, COMPILER, write_lock=True)
        self.assertEqual(len(built.report["bindings"]), 3)
        record = resolve(self.path, compiler=COMPILER).records()["@root"]
        self.assertFalse(record["libraries"]["common.pack"]["used"])
        self.assertNotIn("key", record["imports"]["lib/Join.xum"])

    def test_reserved_key_with_alias(self):
        self.change("PipeAdd.xum", "common.pack", "common.module")
        self.change("xumi.toml", "common.pack", "common.module")
        result = build(self.path, COMPILER, write_lock=True)
        self.assertEqual(result.report["libraries"]["common.module"], "lib/pack.xum")
        self.assertIn("common$module$$Join", result.artifacts["ir"]["definitions"])
        self.change("PipeAdd.xum", "common.module as Pack", "common.module")
        self.cli("project", self.path, "--write-lock", failure="E_NAME")

    def test_private_member_denied_before_cache_publish(self):
        self.change("low/Lower.xum", "Calc.Sum", "Calc.Leaf")
        self.cli("project", self.path, "--write-lock", "--cache", self.cache, failure="E_VISIBILITY")
        self.assertFalse(self.cache.exists())
