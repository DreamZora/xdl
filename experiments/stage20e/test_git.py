"""Real local origins only, with a fresh cache, destination and repository per test."""

from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from .fixture import git, repository, tls_origin


PROJECT = """version = 1
top = "Top"
source = "Top.xum"
[libraries]
"common.math" = "vendor/math/math.xum"
"""

TOP = """import common.math as Math
module Top(in x: bit, out q: bit) {
    inst unit = Math.Op(x = x)
    drive q = unit.q
}
"""


def entry(commit, *, remote="../repo", name="math", key="common.math", leaf="impl/Op.xum"):
    return f"""[[source]]
name = "{name}"
git = {json.dumps(remote)}
rev = "{commit}"
files = ["math.xum", {json.dumps(leaf)}]
libraries = {{ "{key}" = "math.xum" }}
"""


class Fixture(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="xumi vendor ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.repo = self.root / "repo"
        self.cache = self.root / "cache"
        self.app = self.root / "app"
        self.app.mkdir()
        self.spec = self.app / "vendor.toml"
        self.lock = self.app / "vendor.lock"
        self.tree = self.app / "vendor"
        self.op = self.tree / "math/impl/Op.xum"
        (self.app / "Top.xum").write_text(TOP)
        (self.app / "xumi.toml").write_text(PROJECT)

    def specify(self, *sources):
        self.spec.write_text("version = 1\n" + "".join(sources))

    def cli(self, *args, error=None, **env):
        command = [sys.executable, "-m", "xumi_tools.vendor", self.spec, "--cache", self.cache, *args]
        result = subprocess.run(command, capture_output=True, timeout=20, env=os.environ | env)
        if error:
            self.assertEqual(result.returncode, 1, result)
            self.assertFalse(result.stdout)
            failure = json.loads(result.stderr)
            self.assertEqual(failure["code"], error, failure)
            return failure
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(result.stderr)
        return json.loads(result.stdout)


class GitTest(Fixture):
    def test_sha1_revisions(self):
        self.revisions("sha1")

    def test_sha256_revisions(self):
        self.revisions("sha256")

    def revisions(self, kind):
        first, second = repository(self.repo, kind)
        source_before = git(self.repo, "status", "--porcelain")
        self.specify(entry(first))
        self.cli(error="E_VENDOR_LOCK", PATH="")
        self.assertFalse(self.tree.exists() or self.cache.exists())
        initial = self.cli("--write-lock")
        self.assertTrue(initial["installed"])
        self.assertEqual(initial["libraries"], {"common.math": "vendor/math/math.xum"})
        self.assertEqual(initial["files"], 2)
        body = self.op.read_bytes()
        self.assertIn(b"!x", body)
        lock = self.lock.read_bytes()
        self.assertEqual(json.loads(lock)["sha256"]["math/impl/Op.xum"], sha256(body).hexdigest())
        self.assertFalse((self.tree / "math/untouched").exists())
        self.assertFalse(self.cli("--fetch")["installed"])
        self.specify(entry(second))
        for action in ("--fetch", "--offline"):
            self.cli(action, error="E_VENDOR_LOCK", PATH="")
        self.assertEqual(lock, self.lock.read_bytes())
        self.assertEqual(body, self.op.read_bytes())
        self.assertTrue(self.cli("--write-lock")["installed"])
        self.assertNotIn(b"!x", self.op.read_bytes())
        self.specify(entry(first))
        self.assertTrue(self.cli("--write-lock")["installed"])
        self.assertEqual(lock, self.lock.read_bytes())
        self.assertEqual(body, self.op.read_bytes())
        self.assertEqual(len(list(self.cache.iterdir())), 3)
        self.assertEqual(git(self.repo, "status", "--porcelain"), source_before)
        self.repo.rename(self.root / "disconnected")
        self.tree.rename(self.root / "previous")
        self.assertTrue(self.cli(PATH="")["installed"])
        self.assertEqual(body, self.op.read_bytes())
        self.assertFalse(self.cli("--offline", PATH="")["installed"])

    def test_sha1_https_git_and_untrusted_certificate(self):
        self.https("sha1")

    def test_sha256_https_git_and_untrusted_certificate(self):
        self.https("sha256")

    def https(self, kind):
        first, _ = repository(self.repo, kind)
        with tls_origin(self.root, self.repo) as (url, ca, requests):
            self.specify(entry(first, remote=url))
            self.cli("--write-lock", error="E_VENDOR_GIT", GIT_SSL_NO_VERIFY="true")
            self.assertFalse(self.lock.exists() or self.tree.exists())
            self.assertEqual(requests, [])
            self.cli("--write-lock", "--ca-file", ca)
            self.assertIn("GET", requests)
            self.assertIn("POST", requests)
            self.assertIn(b"!x", self.op.read_bytes())
        self.tree.rename(self.root / "before")
        self.assertTrue(self.cli("--offline", PATH="")["installed"])

    def test_invalid_commit_and_empty_cache(self):
        first, _ = repository(self.repo, "sha1")
        self.specify(entry("f" * 40))
        self.cli("--write-lock", error="E_VENDOR_GIT")
        self.assertFalse(self.cache.exists() or self.tree.exists() or self.lock.exists())
        self.specify(entry(first))
        self.cli("--write-lock")
        self.tree.rename(self.root / "old")
        self.cache.rename(self.root / "disconnected")
        self.cli(error="E_VENDOR_CACHE", PATH="")
        self.assertFalse(self.cache.exists() or self.tree.exists())

    def test_rollback_if_lock_cannot_be_published(self):
        from xumi_tools.vendor import vendor

        first, second = repository(self.repo, "sha1")
        self.specify(entry(first))
        self.cli("--write-lock")
        old = self.lock.read_bytes(), self.op.read_bytes()
        self.specify(entry(second))
        with patch.object(Path, "replace", side_effect=OSError("lock failure")):
            with self.assertRaisesRegex(OSError, "lock failure"):
                vendor(self.spec, self.cache, action="write-lock")
        self.assertEqual(old, (self.lock.read_bytes(), self.op.read_bytes()))
        self.assertFalse(list(self.app.glob(".xum-stage-*")))

    def test_edit_during_fetch_is_preserved(self):
        from xumi_tools.vendor import acquire, vendor

        first, second = repository(self.repo, "sha1")
        self.specify(entry(first))
        self.cli("--write-lock")
        lock = self.lock.read_bytes()
        self.specify(entry(second))

        def fetch_then_edit(*args):
            data = acquire(*args)
            self.op.write_text("saved while fetching")
            return data

        with patch("xumi_tools.vendor.acquire", side_effect=fetch_then_edit):
            with self.assertRaisesRegex(ValueError, "changed during fetch"):
                vendor(self.spec, self.cache, action="write-lock")
        self.assertEqual(self.op.read_text(), "saved while fetching")
        self.assertEqual(self.lock.read_bytes(), lock)

    def test_no_ambient_config_or_checkout(self):
        first, _ = repository(self.repo, "sha1")
        marker = self.root / "unexpected"
        hooks = self.root / "hooks"
        hooks.mkdir()
        for name in ("post-checkout", "reference-transaction", "post-merge"):
            script = hooks / name
            script.write_text(f"#!/bin/sh\ntouch '{marker}'\n")
            script.chmod(0o755)
        git(self.repo, "config", "core.hooksPath", str(hooks))
        self.specify(entry(first))
        self.cli("--write-lock", GIT_DIR=str(self.app), GIT_CONFIG_COUNT="1",
                 GIT_CONFIG_KEY_0="core.hooksPath", GIT_CONFIG_VALUE_0=str(hooks),
                 GIT_EXEC_PATH=str(self.app), GIT_OBJECT_DIRECTORY=str(self.app))
        self.assertFalse(marker.exists())
        self.assertFalse((self.tree / ".git").exists())

    def test_bad_origins_and_revisions(self):
        first, _ = repository(self.repo, "sha1")
        for url in ("http://invalid/repo", "file:///tmp/repo", "ssh://host/repo", "ext::anything",
                    "git@host:repo", "https://login:secret@host/path", "https://host/repo?x=y",
                    "https://host/../project", "https://host/name#branch", "--upload-pack=bad"):
            self.specify(entry(first, remote=url))
            self.cli("--write-lock", error="E_VENDOR_ORIGIN", PATH="")
        git(self.repo, "tag", "-a", "release", "-m", "release", first)
        for rev in ("main", first[:12], git(self.repo, "rev-parse", "release")):
            self.specify(entry(rev))
            self.cli("--write-lock", error="E_VENDOR_REV")
        self.assertFalse(self.lock.exists() or self.tree.exists())

    def test_conflicting_dependency_and_binding(self):
        first, second = repository(self.repo, "sha1")
        for other in (entry(first, name="other"),
                      entry(second, name="other", key="other.math", remote="../repo/.")):
            self.specify(entry(first), other)
            self.cli("--write-lock", error="E_VENDOR_CONFLICT", PATH="")
        self.specify(entry(first, key="other.math"))
        self.cli("--write-lock", error="E_LIBRARY", PATH="")
        self.assertFalse(self.cache.exists())

    def test_multiple_sources_share_only_bytes(self):
        first, _ = repository(self.repo, "sha1")
        other, _ = repository(self.root / "extra", "sha256")
        (self.app / "xumi.toml").write_text(PROJECT + '"other.math" = "vendor/extra/math.xum"\n')
        for rev in ("f" * 64, other):
            self.specify(entry(first), entry(rev, remote="../extra", name="extra", key="other.math"))
            if rev == other:
                self.assertEqual(self.cli("--write-lock")["files"], 4)
            else:
                self.cli("--write-lock", error="E_VENDOR_GIT")
                self.assertFalse(self.tree.exists() or self.lock.exists() or self.cache.exists())
        self.assertEqual(len(list(self.cache.iterdir())), 2)
        twin = self.tree / "extra/impl/Op.xum"
        self.assertEqual(twin.read_bytes(), self.op.read_bytes())
        self.assertFalse(twin.samefile(self.op))

    def test_corrupt_lock_cannot_swap_two_cached_files(self):
        first, _ = repository(self.repo, "sha1")
        self.specify(entry(first))
        self.cli("--write-lock")
        self.tree.rename(self.root / "old")
        lock = json.loads(self.lock.read_bytes())
        checksums = lock["sha256"]
        checksums["math/impl/Op.xum"] = checksums["math/math.xum"]
        self.lock.write_text(json.dumps(lock, sort_keys=True, indent=2) + "\n")
        self.cli(error="E_VENDOR_LOCK", PATH="")
        self.assertFalse(self.tree.exists())

    def test_path_and_tree_modes(self):
        first, _ = repository(self.repo, "sha1")
        for path in ("../escaped.xum", "/bad.xum", "impl//bad.xum", "impl\\bad.xum", ".git/a.xum",
                     "./bad.xum", "Link.xum", "Executable.xum", "absent.xum", "math.xum"):
            with self.subTest(path=path):
                self.specify(entry(first, leaf=path))
                self.cli("--write-lock", error="E_VENDOR_PATH")
        self.assertFalse(self.cache.exists() or self.tree.exists() or self.lock.exists())

    def test_changed_files_are_never_replaced(self):
        first, second = repository(self.repo, "sha1")
        self.specify(entry(first))
        self.cli("--write-lock")
        lock, original = self.lock.read_bytes(), self.op.read_bytes()
        self.specify(entry(second))
        self.op.write_text("user edit")
        self.cli("--write-lock", error="E_VENDOR_DIRTY")
        self.assertEqual(self.op.read_text(), "user edit")
        self.op.write_bytes(original)
        extra = self.tree / "notes"
        extra.write_text("keep")
        self.cli("--write-lock", error="E_VENDOR_DIRTY")
        self.assertEqual(extra.read_text(), "keep")
        self.assertEqual(self.lock.read_bytes(), lock)

    def test_corrupt_cache_and_lock(self):
        first, _ = repository(self.repo, "sha1")
        self.specify(entry(first))
        self.cli("--write-lock")
        checksum = sha256(self.op.read_bytes()).hexdigest()
        self.tree.rename(self.root / "old")
        path = self.cache / checksum
        path.write_text("changed")
        for action in ("--offline", "--fetch"):
            self.cli(action, error="E_VENDOR_CACHE")
            self.assertFalse(self.tree.exists())
        path.unlink()
        self.cli(error="E_VENDOR_CACHE")
        self.assertTrue(self.cli("--fetch")["installed"])
        self.lock.write_text("{}")
        self.cli(error="E_VENDOR_LOCK")

    def test_linked_cache_or_destination(self):
        first, _ = repository(self.repo, "sha1")
        self.specify(entry(first))
        self.tree.symlink_to(self.repo)
        self.cli("--write-lock", error="E_VENDOR_DIRTY")
        self.tree.unlink()
        self.cache.symlink_to(self.repo)
        self.cli("--write-lock", error="E_VENDOR_PATH")
        self.cache.unlink()
        self.cli("--write-lock", "--cache", self.repo, error="E_VENDOR_PATH")
        self.cli("--write-lock", "--cache", self.tree / "cache", error="E_VENDOR_PATH")
        self.cli("--write-lock")
        self.op.unlink()
        self.op.symlink_to(self.app / "Top.xum")
        self.cli(error="E_VENDOR_DIRTY")
        self.tree.rename(self.root / "linked")
        cached = next(self.cache.iterdir())
        cached.unlink()
        cached.symlink_to(self.app / "Top.xum")
        self.cli(error="E_VENDOR_CACHE")
        self.assertEqual((self.app / "Top.xum").read_text(), TOP)
        self.assertFalse(self.tree.exists())
