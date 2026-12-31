"""Exercise the real Rust loader and project lock before and after restoring vendor/."""

import json
import os
from pathlib import Path
import subprocess
import sys

from .test_git import Fixture, entry, repository


class CompileTest(Fixture):
    compiler = Path(os.environ.get("XUMI_COMPILER", "target/release/xumi")).resolve()

    def project(self, action, *, fail=False):
        command = [sys.executable, "-m", "xumi_tools.project", self.app / "xumi.toml",
                   "--compiler", self.compiler, action]
        result = subprocess.run(command, env=os.environ | {"PATH": ""}, capture_output=True, timeout=30)
        if fail:
            self.assertEqual(result.returncode, 1, result)
            self.assertFalse(result.stdout)
            return json.loads(result.stderr)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)["units"]["@root"]["sha256"]

    def compile(self, invert):
        command = [self.compiler, "Top.xum", "--library", "common.math=vendor/math/math.xum"]

        def run(*args, data=None):
            return subprocess.check_output([*command, *args], cwd=self.app, input=data, env={}, timeout=15)

        manifest = json.loads(run("--emit", "sources"))
        self.assertEqual([b["key"] for b in manifest["bindings"]], ["common.math"])
        hashes = {r["path"]: r["sha256"] for r in manifest["files"] if r.get("key") == "common.math"}
        expected = json.loads(self.lock.read_bytes())["sha256"]
        self.assertEqual(hashes, {"vendor/" + k: h for k, h in expected.items()})
        rows = [dict(inputs=dict(x=i), expect=dict(q=i ^ invert)) for i in (0, 1)]
        data = "".join(json.dumps(row) + "\n" for row in rows).encode()
        a, b, end = map(json.loads, run("--sim", "-", data=data).splitlines())
        self.assertEqual([a["after"], b["after"]], [r["expect"] for r in rows])
        self.assertEqual(end, dict(checked=2, samples=2, status="ok", engine="interpreter"))
        return [run("--emit", target) for target in ("sv", "v", "rtlil", "gates")]

    def test_sha1_application(self):
        self.replay("sha1")

    def test_sha256_application(self):
        self.replay("sha256")

    def replay(self, kind):
        first, second = repository(self.repo, kind)
        self.specify(entry(first))
        self.cli("--write-lock")
        base = self.compile(1)
        old = self.project("--write-lock")
        self.specify(entry(second))
        self.cli("--write-lock")
        changed = self.compile(0)
        self.assertTrue(all(a != b for a, b in zip(base, changed)))
        self.assertEqual(self.project("--locked", fail=True)["code"], "E_LOCK")
        self.specify(entry(first))
        self.cli("--write-lock")
        self.assertEqual(self.compile(1), base)
        self.assertEqual(self.project("--locked"), old)

        self.tree.rename(self.root / "disconnected")
        self.repo.rename(self.root / "unavailable")
        self.project("--locked", fail=True)
        self.assertFalse(self.tree.exists())
        self.cli("--offline", PATH="")
        self.assertEqual(self.compile(1), base)
        self.assertEqual(self.project("--locked"), old)
