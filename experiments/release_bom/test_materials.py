"""Offline controls for release material collection and relink inputs."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ..stage72 import TARGET, digest, encode
from . import PACKAGE, glibc_files, package_name, safe
from .review import check_release, receipt_path


class ReleaseMaterials(unittest.TestCase):
    def test_material_versions_have_separate_artifacts_and_evidence(self):
        self.assertEqual(package_name("1.0.0"), PACKAGE)
        self.assertEqual(receipt_path("1.0.0").name, "receipt.json")
        self.assertNotEqual(package_name("1.0.1"), PACKAGE)
        self.assertEqual(receipt_path("1.0.1").name, "receipt-1.0.1.json")
        for choose in (package_name, receipt_path):
            with self.assertRaises(ValueError):
                choose("1.0.2")

    def test_old_trial_receipt_or_payload_cannot_enter_patch_release(self):
        info = dict(schema=1, commit="test", target=TARGET, version="1.0.1",
                    channel="stable", sha256={"xdl": "test"})
        check_release(info, "test", "1.0.1")
        for change in (dict(trial_sha256=None), dict(version="1.0.0"),
                       dict(schema=True), dict(channel="release-candidate"), dict(commit="wrong"),
                       dict(sha256={"stdlib/trial.xdl": "test"}),
                       dict(sha256={"stdlib/trial/XExtend.xdl": "test"})):
            with self.subTest(change=change), self.assertRaises(ValueError):
                check_release(info | change, "test", "1.0.1")
        check_release(dict(info, version="1.0.0", trial_sha256="test"), "test", "1.0.0")

    def test_refuse_private_paths_and_empty_members(self):
        safe({"source/src/main.rs": b"fn main() {}"})
        for entry in ({"source/x": bytes(Path.home())}, {"source/x": bytes(Path.cwd())},
                      {"notices/empty": b""}, {"../cargo.jsonl": b"raw"}, {"/etc/x": b"abs"}):
            with self.assertRaises(ValueError):
                safe(entry)

    def test_exact_glibc_members_only(self):
        with TemporaryDirectory() as name:
            cache = Path(name)
            (cache / "extra").write_bytes(b"local")
            src = cache / "example.dsc"
            src.write_bytes(b"source")
            with patch("experiments.release_bom.SOURCES", {src.name: digest(b"source")}):
                self.assertEqual(glibc_files(cache), {"glibc/example.dsc": b"source"})
                src.write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError, "glibc source mismatch"):
                    glibc_files(cache)

    def test_changed_object_rejected_before_link(self):
        with TemporaryDirectory() as name:
            root = Path(name)
            script = Path(__file__).with_name("relink.py")
            (root / script.name).write_bytes(script.read_bytes())
            (root / "a.o").write_bytes(b"wrong")
            (root / "inventory.json").write_bytes(encode(dict(files={"a.o": digest(b"ok")})))
            proc = subprocess.run([sys.executable, "-I", script.name], cwd=root, capture_output=True)
            self.assertEqual(proc.returncode, 2)
            self.assertIn(b"changed material: a.o", proc.stderr)
            self.assertFalse((root / "xdl-relinked").exists())
