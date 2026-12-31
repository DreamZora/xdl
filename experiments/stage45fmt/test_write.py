from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from xumi_tools.editor.write import write_source
from ..editor import COMPILER


RAW = "module X(in x:bit,out q:bit){\r\n drive q=x//😀  \r\n}".encode()
NICE = "module X(in x: bit, out q: bit) {\r\n    drive q = x //😀  \r\n}".encode()


def fmt(*args, data=b""):
    result = subprocess.run([sys.executable, "-m", "xumi_tools", "editor", "fmt", *args],
                            input=data, capture_output=True, timeout=20)
    if b"Traceback" in result.stderr:
        raise AssertionError(result.stderr)
    return result


class SafeWrite(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.path = self.root / "模块.xum"
        self.path.write_bytes(RAW)

    def write(self, path, *args):
        return fmt("--write", path, "--compiler", COMPILER, *args)

    def test_output_check_and_checked_write(self):
        p = self.path
        p.chmod(0o640)
        self.assertEqual(fmt(p).stdout, NICE)
        self.assertEqual(fmt("--check", p).returncode, 1)
        self.assertEqual(p.read_bytes(), RAW)
        result = self.write(p)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b"", b""))
        self.assertEqual(p.read_bytes(), NICE)
        self.assertEqual(p.stat().st_mode & 0o777, 0o640)
        identity = p.stat()
        self.assertEqual(self.write(p).returncode, 0)
        self.assertEqual((p.stat().st_ino, p.stat().st_mtime_ns), (identity.st_ino, identity.st_mtime_ns))
        self.assertEqual(fmt("--check", p).returncode, 0)
        self.assertEqual(fmt("--write", "--check", p).returncode, 2)
        self.assertEqual(fmt("--write", "--compiler", COMPILER, data=RAW).returncode, 2)
        self.assertEqual(list(self.root.iterdir()), [p])

    def test_malformed_and_semantically_invalid_sources(self):
        for raw in (b'{\n"', b"\xff", RAW.replace(b"q=x", b"q=missing"), RAW.replace(b"q=x", b"q=")):
            self.path.write_bytes(raw)
            failure = self.write(self.path)
            self.assertEqual((failure.returncode, failure.stdout), (2, b""))
            self.assertEqual(self.path.read_bytes(), raw)
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_refuse_unchecked_candidates_and_preserve_concurrent_edits(self):
        with patch("xumi_tools.editor.write.format_text", return_value=NICE.decode().replace("= x", "= missing")):
            with self.assertRaisesRegex(ValueError, "E_NAME"):
                write_source(self.path, COMPILER)
        self.assertEqual(self.path.read_bytes(), RAW)
        with patch("xumi_tools.editor.write.os.replace", side_effect=OSError("no rename")):
            with self.assertRaisesRegex(OSError, "no rename"):
                write_source(self.path, COMPILER)
        self.assertEqual(self.path.read_bytes(), RAW)
        with patch("xumi_tools.editor.write.os.fsync", side_effect=lambda _: self.path.write_bytes(b"edited")):
            with self.assertRaisesRegex(ValueError, "source changed"):
                write_source(self.path, COMPILER)
        self.assertEqual(self.path.read_bytes(), b"edited")
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_alias_and_permission_checks(self):
        self.path.chmod(0o444)
        self.assertEqual(self.write(self.path).returncode, 2)
        self.path.chmod(0o644)
        alias = self.root / "link.xum"
        alias.symlink_to(self.path)
        self.assertEqual(self.write(alias).returncode, 2)
        alias.unlink()
        alias.hardlink_to(self.path)
        self.assertEqual(self.write(self.path).returncode, 2)
        self.assertEqual(alias.read_bytes(), RAW)
        self.assertEqual(alias.stat().st_ino, self.path.stat().st_ino)

    def test_unused_private_body_must_not_be_mistaken_for_checked_source(self):
        work = self.root / "project"
        shutil.copytree("experiments/logical_project/workspace", work)
        manifest = work / "xumi.toml"
        member = work / "lib/Spare.xum"
        bad = member.read_bytes().replace(b"q = d", b"q=missing")
        member.write_bytes(bad)
        failure = self.write(member, "--project", manifest)
        self.assertEqual(failure.returncode, 2)
        self.assertIn(b"not checked by this top", failure.stderr)
        self.assertEqual(member.read_bytes(), bad)
        self.assertEqual(self.write(self.path, "--project", manifest).returncode, 2)
        self.assertEqual(self.path.read_bytes(), RAW)

    def test_project_image_disguised_as_source(self):
        work = self.root / "project"
        shutil.copytree("experiments/stage39hold/project", work)
        manifest = work / "xumi.toml"
        manifest.write_text(manifest.read_text().replace("old.hex", "old.xum"))
        image = work / "old.xum"
        image.write_bytes(RAW)
        failure = self.write(image, "--project", manifest)
        self.assertEqual(failure.returncode, 2)
        self.assertIn(b"image", failure.stderr)
        self.assertEqual(image.read_bytes(), RAW)
