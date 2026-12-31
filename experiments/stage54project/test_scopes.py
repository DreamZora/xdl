"""Only direct dependencies may supply public indices, regardless of import spelling."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from experiments.stage54perf.fixture import LIBS, PACKAGES, sources
from xumi_tools.project import ProjectError, build, resolve

EXE = Path(os.getenv("XUMI_COMPILER", "target/release/xumi")).resolve()


class Scopes(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="extension scopes ")
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        sources(self.work, True)
        self.a, self.b = [self.work / p for p in PACKAGES]
        self.package = self.a / "package.toml"
        self.body = self.a / "Calculate.xum"
        self.top = self.work / "Product.xum"
        self.manifest = self.work / "xumi.toml"
        self.lock = self.work / "xumi.lock"
        self.cache = self.work / "cache"
        self.common = 'version=1\ntop="Product"\nsource="Product.xum"\n[tests]\nshort="base.jsonl"\n'
        self.manifest.write_text(self.common)

    def relative(self):
        self.body.write_text(self.body.read_text().replace(
            'import bench.base.ops as Base', 'import Cells from "../../../second root/bench/base/ops.xum"'
        ).replace('Base.', 'Cells.'))

    def check_denied(self, roots, message):
        with self.assertRaises(ProjectError) as error:
            build(self.manifest, EXE, extensions=roots, cache=self.cache, write_lock=True)
        self.assertEqual(error.exception.code, "E_EXTENSION")
        self.assertIn(message, str(error.exception))

    def test_private_dependency_usable_only_by_direct_caller(self):
        first = build(self.manifest, EXE, extensions=[self.a], cache=self.cache, write_lock=True)
        self.assertEqual(first.report["libraries"], LIBS)
        self.assertEqual(first.report["extensions"]["roots"], {"bench.exec": "bench.exec"})
        self.assertEqual(first.report["units"]["@root"]["traces"]["short"]["checked"], 8)
        self.assertEqual(build(self.manifest, EXE, extensions=[self.a, self.b],
                               write_lock=True).artifacts, first.artifacts)
        lock = self.lock.read_bytes()
        good = self.top.read_text()
        for edge in ('import bench.base.ops as Extra',
                     f'import Cells from "{LIBS["bench.base.ops"]}"'):
            with self.subTest(edge=edge):
                self.top.write_text(edge + "\n" + good)
                self.check_denied([self.a], "Product.xum:1:")
                self.assertEqual(self.lock.read_bytes(), lock)

    def test_unrelated_root_and_library_root_cannot_fill_a_missing_dependency(self):
        first = build(self.manifest, EXE, extensions=[self.a, self.b], cache=self.cache, write_lock=True)
        old = self.package.read_text()
        self.package.write_text(old.split("[dependencies]")[0])
        self.check_denied([self.a, self.b], "bench.base.ops")
        self.manifest.write_text('library_roots=["second root"]\n' + self.common)
        self.check_denied([self.a], "bench.base.ops")
        self.manifest.write_text(self.common)
        logical = self.body.read_text()
        self.relative()
        for roots in ([self.a], [self.a, self.b]):
            self.check_denied(roots, "Calculate.xum:1:")
        self.package.write_text(old)
        self.body.write_text(logical)
        clean = build(self.manifest, EXE, extensions=[self.b, self.a], cache=self.cache, locked=True)
        self.assertEqual(clean.report["units"]["@root"]["state"], "reused")
        self.assertEqual(clean.artifacts, first.artifacts)

    def test_relative_dependency_requires_export_and_member_ownership(self):
        self.relative()
        build(self.manifest, EXE, extensions=[self.a], write_lock=True)
        dependency = self.b / "package.toml"
        old = dependency.read_text()
        dependency.write_text(old.split("[libraries]")[0])
        self.check_denied([self.a], "Calculate.xum:1:")
        dependency.write_text(old)
        (self.b / "ops.xum").write_text(
            'library Cells { export Multiply from "../../../first root/bench/exec/Moved.xum" }\n')
        (self.b / "Multiply.xum").rename(self.a / "Moved.xum")
        self.package.write_text(self.package.read_text().replace("[files]", '[files]\nmoved="Moved.xum"'))
        dependency.write_text(old.replace('body="Multiply.xum"', ""))
        self.check_denied([self.a], "Moved.xum")

    def test_same_package_relative_index_must_be_registered(self):
        self.relative()
        self.body.write_text(self.body.read_text().replace("../../../second root/bench/base/", ""))
        for old, new in [("ops.xum", "internal.xum"), ("Multiply.xum", "Multiply.xum")]:
            (self.b / old).rename(self.a / new)
        self.body.write_text(self.body.read_text().replace("ops.xum", "internal.xum"))
        old = self.package.read_text().split("[dependencies]")[0]
        self.package.write_text(old)
        self.check_denied([self.a], "internal.xum")
        self.package.write_text(old.replace("[files]", '[files]\ninternal="internal.xum"\nleaf="Multiply.xum"'))
        build(self.manifest, EXE, extensions=[self.a], write_lock=True)
        self.assertIn(PACKAGES[0] + "/internal.xum", json.loads(self.lock.read_text())["imports"])

    def test_unlisted_hard_links_cannot_publish_private_sources(self):
        alias = self.work / "linked"
        alias.mkdir()
        for name in ("ops.xum", "Multiply.xum"):
            (alias / name).hardlink_to(self.b / name)
        # There is no other import of this private package. The compiler
        # thus sees just one path to each input, never the declared spelling.
        self.top.write_text('import Cells from "linked/ops.xum"\n'
                            'module Product(in x:uint[8], in y:uint[8], out value:uint[16]) {\n'
                            '    inst op = Cells.Multiply(x=x, y=y)\n    drive value = op.value\n}\n')
        self.manifest.write_text(self.common.split("[tests]")[0])
        self.check_denied([self.a], "linked/")
        self.assertFalse(self.lock.exists())

    def test_indirect_package_is_not_a_direct_dependency(self):
        middle = self.work / "middle"
        middle.mkdir()
        (middle / "package.toml").write_text(
            'schema=1\nname="middle"\nversion="1.0.0"\n[dependencies]\n'
            f'"bench.base"="../{PACKAGES[1]}"\n')
        self.package.write_text(self.package.read_text().split("[dependencies]")[0]
                                + '[dependencies]\nmiddle="../../../middle"\n')
        self.check_denied([self.a], "bench.base.ops")
        self.relative()
        self.check_denied([self.a], "Calculate.xum:1:")

    def test_rename_is_public_only_and_conflicts_fail_closed(self):
        self.manifest.write_text(f'extensions={{local="{PACKAGES[0]}"}}\n' + self.common)
        self.check_denied([], "bench.exec.ops")
        self.top.write_text(self.top.read_text().replace("bench.exec.ops", "local.ops"))
        ok = build(self.manifest, EXE, write_lock=True)
        self.assertEqual(set(ok.report["libraries"]), {"local.ops", "bench.base.ops"})
        self.manifest.write_text(f'extensions={{"bench.base"="{PACKAGES[0]}"}}\n' + self.common)
        with self.assertRaisesRegex(ProjectError, "conflicting extension library bench.base.ops"):
            resolve(self.manifest, compiler=EXE)
