from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from xumi_tools.project import ProjectError, encoded, resolve
from xumi_tools.project.manifest import library_flags, library_options


class LibraryTables(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.manifest = self.work / "xumi.toml"
        self.base = 'version=1\ntop="Top"\nsource="Top.xum"\n'
        (self.work / "Top.xum").write_text("module Top() {}")
        self.index = self.work / "lib name.xum"
        self.index.write_text('library Math { export One from "One.xum" }')
        self.binding = '[libraries]\n"common.math" = "lib name.xum"\n'
        self.manifest.write_text(self.base + self.binding)

    def test_relative_binding_unused_index_and_legacy(self):
        unit = resolve(self.manifest)
        self.assertEqual(unit.libraries, {"common.math": self.index})
        self.assertEqual(unit.local_libraries, unit.libraries)
        self.assertEqual(unit.libs, ())
        lock = unit.lock()
        self.assertEqual(lock["libraries"]["common.math"]["path"], self.index.name)
        unit.lockfile.write_bytes(encoded(lock))
        self.index.write_text(self.index.read_text() + "\n")
        with self.assertRaisesRegex(ProjectError, "libraries / common.math / sha256"):
            resolve(self.manifest).verify_lock()
        self.manifest.write_text(self.base)
        legacy = resolve(self.manifest)
        self.assertNotIn("libraries", legacy.lock())
        self.assertNotIn("libraries", legacy.records()["@root"])

    def test_bad_keys_values_and_paths(self):
        for row in ['"a..b"="lib name.xum"', '"3group.math"="lib name.xum"',
                    '"lib.α"="lib name.xum"', 'common.math="lib name.xum"',
                    '"lib-1"="lib name.xum"', '"a.b"=4', '"a.b"="missing.xum"',
                    f'"a.b"="{self.index}"', '"a.b"="xumi.toml"']:
            with self.subTest(row=row):
                self.manifest.write_text(self.base + "[libraries]\n" + row)
                with self.assertRaises(ProjectError):
                    resolve(self.manifest)

    def test_cli_keys_duplicate_and_equals_in_path(self):
        args = ["a=with=equals.xum", "_my.Key_1=lib name.xum"]
        self.assertEqual(library_flags(library_options(args)),
                         ["--library", args[1], "--library", args[0]])
        for bad in ["", "a", "abc=", "a=b.xum", "1a.f=b.xum"]:
            with self.subTest(bad=bad), self.assertRaises(ProjectError):
                library_options([*args, bad])

    def test_shared_key_and_conflict(self):
        sub = self.work / "sub"
        sub.mkdir()
        (sub / "Child.xum").write_text("module Child() {}")
        self.manifest.write_text(self.base + self.binding +
                                 '[dependencies]\nkid={path="sub/pkg.toml",version="1.0.0"}')
        child = sub / "pkg.toml"
        body = (self.base.replace("Top", "Child") + '[package]\nname="kid"\nversion="1.0.0"\n'
                + self.binding.replace("lib name.xum", "../lib name.xum"))
        child.write_text(body)
        project = resolve(self.manifest)
        self.assertEqual(project.library_paths(), {"common.math": "lib name.xum"})
        self.assertEqual(project.dependencies["kid"].library_paths(), {"common.math": "../lib name.xum"})
        self.assertEqual(project.lock()["packages"]["kid"]["libraries"], project.lock()["libraries"])
        (sub / "other.xum").write_bytes(self.index.read_bytes())
        child.write_text(body.replace("../lib name.xum", "other.xum"))
        with self.assertRaisesRegex(ProjectError, "conflicting library common.math"):
            resolve(self.manifest)
