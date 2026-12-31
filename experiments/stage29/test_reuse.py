"""Cross-key reuse must never weaken lock, source, hardware or diagnostic checks."""

import importlib
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from xumi_tools.project import build, ProjectError
from xumi_tools.project import reuse
from .__main__ import ALL, FIXTURE, REPO, STEPS, cache_files, change

COMPILER = Path(os.getenv("XUMI_COMPILER", "target/release/xumi")).resolve()
BUILDER = importlib.import_module("xumi_tools.project.build")


class ReuseTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = shutil.copytree(FIXTURE, Path(temp.name) / "workspace")
        change(self.root, "initial")
        self.manifest = self.root / "xumi.toml"
        self.lock = self.root / "xumi.lock"
        self.cache = Path(temp.name) / "cache"
        self.spare = self.root / "lib/Spare.xum"
        self.original = self.run_build()

    def run_build(self, *, enabled=True, locked=False, cold=False):
        return build(self.manifest, COMPILER, cache=None if cold else self.cache,
                     reuse_unused=enabled, events=True, locked=locked, write_lock=not locked)

    def expect_failure(self, code, *, locked=False):
        before = self.lock.read_bytes(), cache_files(self.cache)
        messages = []
        for cold in (False, True):
            with self.assertRaises(ProjectError) as failure:
                self.run_build(locked=locked, cold=cold, enabled=not cold)
            e = failure.exception
            self.assertEqual(e.code, code)
            messages.append((str(e), e.context))
            self.assertEqual(before, (self.lock.read_bytes(), cache_files(self.cache)))
        self.assertEqual(*messages)

    def expect_rebuilt(self, expected):
        with patch.object(BUILDER, "_compile", wraps=BUILDER._compile) as compile_unit:
            result = self.run_build()
        self.assertEqual(sorted(call.args[0].name for call in compile_unit.call_args_list), expected)
        cold = self.run_build(cold=True, enabled=False)
        self.assertEqual(result.artifacts, cold.artifacts)
        for name, row in result.report["units"].items():
            self.assertEqual(row["state"], "rebuilt" if name in expected else "reused")
            self.assertEqual(dict(row, state="rebuilt"), cold.report["units"][name])
        return result

    def connect(self):
        source = self.root / "lib/Sum.xum"
        source.write_text(source.read_text().replace(
            "inst add =", "inst probe = Spare(d = bit_at(a, 0))\n    inst add ="))

    def test_stale_lock_full_keys_and_one_shared_check(self):
        before = self.lock.read_bytes(), cache_files(self.cache)
        change(self.root, "unused")
        self.expect_failure("E_LOCK", locked=True)
        with patch.object(reuse, "_standalone", wraps=reuse._standalone) as check:
            updated = self.expect_rebuilt([])
        self.assertEqual(check.call_count, 1)
        self.assertNotEqual(before[0], self.lock.read_bytes())
        self.assertEqual(before[1], cache_files(self.cache))
        for name in ALL:
            self.assertNotEqual(updated.report["units"][name]["key"],
                                self.original.report["units"][name]["key"])
        self.assertEqual(updated, self.run_build(locked=True))
        # The opt-in client never seeds a synthetic hit for conservative clients.
        normal = self.run_build(enabled=False, locked=True)
        self.assertTrue(all(u["state"] == "rebuilt" for u in normal.report["units"].values()))

    def test_body_error_falls_back_then_fails_when_reachable(self):
        self.spare.write_text(self.spare.read_text().replace("drive q = d", "drive q = "))
        self.expect_rebuilt(ALL)  # The compiler only elaborates reachable bodies.
        self.connect()
        self.expect_failure("E_SYNTAX")
        change(self.root, "unused")
        result = self.expect_rebuilt(ALL)
        self.assertIn("lib/Spare.xum", result.report["units"]["@root"]["instantiated"])

    def test_stale_hint_cannot_hide_active_source(self):
        hints = {p: p.read_bytes() for p in (self.cache / "unused-v1").iterdir()}
        self.connect()
        self.expect_rebuilt(ALL)
        for path, previous in hints.items():
            path.write_bytes(previous)
        change(self.root, "unused")
        self.expect_rebuilt(ALL)

    def test_bad_header_import_and_visibility(self):
        text = self.spare.read_text()
        self.spare.write_text(text.replace("module Spare", "module "))
        self.expect_failure("E_NAME")
        self.spare.write_text("import unknown.lib\n" + text)
        self.expect_failure("E_IMPORT")
        change(self.root, "unused")
        index = self.root / "lib/math.xum"
        index.write_text(index.read_text().replace("export Sum", "private Sum")
                         .replace("private Spare", "export Spare"))
        self.expect_failure("E_VISIBILITY")

    def test_index_alias_and_shared_implementation(self):
        change(self.root, "unused")
        index = self.root / "lib/math.xum"
        index.write_text(index.read_text() + "\n")
        self.expect_rebuilt(ALL)
        lower = self.root / "low/Lower.xum"
        lower.write_text(lower.read_text().replace("Calc", "Alias"))
        self.expect_rebuilt(["@root", "low"])
        change(self.root, "private")
        self.expect_rebuilt(ALL)

    def test_changed_binding_in_unused_module(self):
        self.spare.write_text("import basic.ops as Ops\n" + self.spare.read_text())
        result = self.expect_rebuilt(ALL)
        self.assertEqual(len(result.report["bindings"]), 5)

    def test_corrupt_hint_or_prior_artifact_rejected(self):
        change(self.root, "unused")
        hint = next((self.cache / "unused-v1").iterdir())
        clean = hint.read_bytes()
        key = self.original.report["units"]["low"]["key"]
        artifact = self.cache / (key + ".json")
        for path, field in ((hint, "unused"), (artifact, "result")):
            data = json.loads(path.read_bytes())
            data[field] = {}
            path.write_text(json.dumps(data))
            before = self.lock.read_bytes(), cache_files(self.cache)
            with self.assertRaises(ProjectError) as failure:
                self.run_build()
            self.assertEqual(failure.exception.code, "E_CACHE")
            self.assertEqual(before, (self.lock.read_bytes(), cache_files(self.cache)))
            hint.write_bytes(clean)
        artifact.unlink()
        self.expect_rebuilt(["low"])

    def test_real_compile_calls_including_failures(self):
        for enabled in (False, True):
            cache = self.cache.parent / f"count-{enabled}"
            with patch.object(reuse, "_standalone", wraps=reuse._standalone) as checks:
                for name, misses, code in STEPS:
                    if name != "initial":
                        change(self.root, name)
                    with patch.object(BUILDER, "_compile", wraps=BUILDER._compile) as calls:
                        try:
                            build(self.manifest, COMPILER, events=True, cache=cache,
                                  write_lock=True, reuse_unused=enabled)
                        except ProjectError as exc:
                            self.assertEqual(exc.code, code)
                        else:
                            self.assertIsNone(code)
                    expected = ALL if name == "wrong_vectors" else (misses or [])
                    if enabled and name == "unused":
                        expected = []
                    self.assertEqual(sorted(c.args[0].name for c in calls.call_args_list), expected, name)
                self.assertEqual(checks.call_count, int(enabled))

    def test_path_import_and_rom_inputs(self):
        rom = REPO / "examples/storage"
        self.manifest.write_text(
            'version=1\ntop="Rom"\nsource="Rom.xum"\n[images]\nCODE="rom.hex"\n'
            '[tests]\nread="rom.jsonl"\n')
        (self.root / "Rom.xum").write_text(
            'import Bits from "Bits.xum"\n' + (rom / "rom.xum").read_text())
        (self.root / "Bits.xum").write_text('library Bits { export Spare from "lib/Spare.xum" }\n')
        image, vectors = self.root / "rom.hex", self.root / "rom.jsonl"
        shutil.copyfile(rom / image.name, image)
        shutil.copyfile(rom / vectors.name, vectors)
        self.expect_rebuilt(["@root"])
        change(self.root, "unused")
        self.expect_rebuilt([])
        image.write_text(image.read_text().replace("0a", "0b"))
        self.expect_failure("E_LOCK", locked=True)
        self.expect_failure("E_MISMATCH")
        vectors.write_text(vectors.read_text().replace('"q":10', '"q":11'))
        self.expect_rebuilt(["@root"])
        self.manifest.write_text(self.manifest.read_text().replace("rom.hex", "lib/Spare.xum"))
        self.expect_failure("E_IMAGE")

    def test_move_and_restore(self):
        self.root = self.root.rename(self.root.with_name("new workspace"))
        self.manifest = self.root / "xumi.toml"
        change(self.root, "unused")
        self.expect_rebuilt([])
        change(self.root, "undo_unused")
        self.expect_rebuilt([])


if __name__ == "__main__":
    unittest.main()
