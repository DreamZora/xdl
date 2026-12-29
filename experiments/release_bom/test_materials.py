"""Offline controls for release material collection and relink inputs."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ..stage72 import digest, encode
from . import glibc_files, safe


class ReleaseMaterials(unittest.TestCase):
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
