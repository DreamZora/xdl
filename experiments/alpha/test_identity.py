"""The checked-out branch, a tag alias or an edited manifest cannot rename a release."""
from contextlib import chdir
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from . import manifest
from .identity import from_cargo, resolve


class VersionTests(unittest.TestCase):
    def test_release_channels(self):
        for version, tag, channel in (
            ("0.1.0-alpha.1", "v0.1.0a1", "alpha"),
            ("1.20.3-beta.0", "v1.20.3b0", "beta"),
            ("1.2.3-rc.10", "v1.2.3-rc.10", "rc"),
            ("1.0.1", "v1.0.1", "stable"),
        ):
            with self.subTest(version=version):
                pkg = dict(name="xdl", version=version)
                plan = from_cargo("rev", pkg, [pkg])
                self.assertEqual(manifest(plan)["channel"], channel)
                self.assertEqual(plan.describe(), dict(
                    commit="rev", tag=tag, version=version, channel=channel, prerelease=channel != "stable",
                    kit=f"xdl-{tag[1:]}-linux-x86_64.tar.gz",
                    materials=f"xdl-{tag[1:]}-linux-x86_64-materials.tar.gz",
                ))

    def test_invalid_versions_and_locks(self):
        for version in ("1.0", "01.0.0", "0.1.0a1", "1.0.1-rc", "1.2.3-alpha.01",
                        "1.0.1-rc.1.2", "1.2.3+hash", "1.2.3\n", "1.0.0-pre.1"):
            pkg = dict(name="xdl", version=version)
            with self.subTest(version=version), self.assertRaisesRegex(ValueError, "unsupported"):
                from_cargo("rev", pkg, [pkg])
        pkg = dict(name="xdl", version="0.1.0")
        for locked in ([], [pkg, pkg], [dict(pkg, version="0.1.1")]):
            with self.subTest(locked=locked), self.assertRaisesRegex(ValueError, "Cargo.lock"):
                from_cargo("rev", pkg, locked)

    def test_annotated_tag_reads_only_its_commit(self):
        with TemporaryDirectory() as tmp, chdir(tmp):
            def git(*args):
                return subprocess.check_output(
                    ["git", "-c", "user.name=Release", "-c", "user.email=test@example.org",
                     "-c", "commit.gpgSign=false", *args], text=True).strip()

            git("init", "-q", "--object-format=sha256", "-b", "main")
            pkg = 'name = "xdl"\nversion = "0.2.1-alpha.2"\n'
            Path("Cargo.toml").write_text("[package]\n" + pkg)
            Path("Cargo.lock").write_text("[[package]]\n" + pkg)
            git("add", "Cargo.toml", "Cargo.lock")
            git("commit", "-qm", "first")
            commit = git("rev-parse", "HEAD")
            git("tag", "-a", "v0.2.1a2", "-m", "test tag")
            Path("Cargo.toml").write_text("[package]\n" + pkg.replace("-alpha.2", ""))
            git("commit", "-qam", "edited manifest only")
            release = resolve("refs/tags/v0.2.1a2", "v0.2.1a2")
            self.assertEqual(release.commit, commit)
            self.assertEqual(release.version, "0.2.1-alpha.2")
            with self.assertRaisesRegex(ValueError, "expected tag v0.2.1a2"):
                resolve(commit, "v0.2.1-alpha.2")
            with self.assertRaisesRegex(ValueError, "Cargo.lock"):
                resolve("HEAD")
