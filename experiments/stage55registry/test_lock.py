import json
import os
from pathlib import Path
from shutil import copytree
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[2]
EXE = Path(os.environ.get("XUMI_COMPILER", ROOT / "target/release/xumi")).resolve()


@unittest.skipUnless(EXE.is_file(), "requires the native Xumi compiler")
class LockEncoding(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        package = copytree(ROOT / "examples/stage54bind/local", self.base / "器件 𠀀")
        self.native = [EXE, "--extension", package.name, "--emit", "extension-lock"]
        self.python = [sys.executable, "-m", "xumi_tools", "extensions", "--extension", package.name]
        self.lock = self.base / "lock.json"

    def invoke(self, command, error=None):
        process = subprocess.run(command, cwd=self.base, capture_output=True, timeout=20,
                                 env=dict(os.environ, PYTHONPATH=str(ROOT)))
        if error is None:
            self.assertEqual(process.returncode, 0, process.stderr)
        else:
            self.assertNotEqual(process.returncode, 0)
            self.assertIn(error, process.stderr)
            self.assertFalse(process.stdout)
        return process.stdout

    def test_both_writers_replay_unicode_paths(self):
        native = self.invoke(self.native)
        escaped = self.invoke(self.python)
        self.assertIn("器件 𠀀".encode(), native)
        self.assertIn(b"\\ud840\\udc00", escaped)
        self.assertEqual(json.loads(native), json.loads(escaped))
        self.lock.write_bytes(native)
        self.assertEqual(self.invoke([*self.python, "--locked", self.lock]), escaped)
        self.lock.write_bytes(escaped)
        self.assertEqual(self.invoke([*self.native, "--extension-lock", self.lock]), native)

    def test_last_value_wins_would_hide_the_fault(self):
        native = self.invoke(self.native)
        changed = native.replace(b'"version":', b'"version": "9.9.9", "version":', 1)
        self.assertNotEqual(native, changed)
        self.assertEqual(json.loads(native), json.loads(changed))
        self.lock.write_bytes(changed)
        self.invoke([*self.python, "--locked", self.lock], b"E_EXTENSION")
        self.invoke([*self.native, "--extension-lock", self.lock], b"E_LOCK")
