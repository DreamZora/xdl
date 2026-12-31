"""The checked-out branch, a tag alias or an edited manifest cannot rename a release."""
from contextlib import chdir
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from experiments.stage72 import archive, read_members
from . import addon, manifest
from .identity import from_cargo, resolve


def git(*args):
    return subprocess.check_output(
        ["git", "-c", "user.name=Release", "-c", "user.email=test@example.org",
         "-c", "commit.gpgSign=false", *args], text=True).strip()


class VersionTests(unittest.TestCase):
    def test_release_channels(self):
        for version, tag, channel in (
            ("0.1.0-alpha.1", "v0.1.0a1", "alpha"),
            ("1.20.3-beta.0", "v1.20.3b0", "beta"),
            ("1.2.3-rc.10", "v1.2.3-rc.10", "rc"),
            ("1.0.1", "v1.0.1", "stable"),
        ):
            with self.subTest(version=version):
                pkg = dict(name="xumi", version=version)
                plan = from_cargo("rev", pkg, [pkg])
                self.assertEqual(manifest(plan)["channel"], channel)
                self.assertEqual(manifest(plan)["rights"]["scope"], "Xumi-owned materials")
                self.assertEqual(plan.source_suffix, ".xum")
                self.assertEqual(plan.describe(), dict(
                    commit="rev", tag=tag, version=version, channel=channel, prerelease=channel != "stable",
                    kit=f"xumi-{tag[1:]}-linux-x86_64.tar.gz",
                    materials=f"xumi-{tag[1:]}-linux-x86_64-materials.tar.gz",
                ))

    def test_invalid_versions_and_locks(self):
        for version in ("1.0", "01.0.0", "0.1.0a1", "1.0.1-rc", "1.2.3-alpha.01",
                        "1.0.1-rc.1.2", "1.2.3+hash", "1.2.3\n", "1.0.0-pre.1"):
            pkg = dict(name="xumi", version=version)
            with self.subTest(version=version), self.assertRaisesRegex(ValueError, "unsupported"):
                from_cargo("rev", pkg, [pkg])
        pkg = dict(name="xumi", version="0.1.0")
        for locked in ([], [pkg, pkg], [dict(pkg, name="xdl")], [dict(pkg, version="0.1.1")]):
            with self.subTest(locked=locked), self.assertRaisesRegex(ValueError, "Cargo.lock"):
                from_cargo("rev", pkg, locked)

    def test_historical_alpha_keeps_its_own_compiler_and_rights(self):
        # The first alpha and the development tree can share a Cargo version.
        first = resolve("612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89", "v0.1.0a1")
        self.assertEqual(first.compiler, "xdl")
        self.assertEqual(first.source_suffix, ".xdl")
        self.assertEqual(manifest(first)["rights"]["scope"], "XDL-owned materials")
        self.assertEqual(first.archives, ("xdl-0.1.0a1-linux-x86_64.tar.gz",
                                          "xdl-0.1.0a1-linux-x86_64-materials.tar.gz"))

    def test_annotated_tag_reads_only_its_commit(self):
        with TemporaryDirectory() as tmp, chdir(tmp):
            git("init", "-q", "--object-format=sha256", "-b", "main")
            pkg = 'name = "xumi"\nversion = "0.2.1-alpha.2"\n'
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
            self.assertEqual(release.archives, (release.kit, release.materials))
            with self.assertRaisesRegex(ValueError, "expected tag v0.2.1a2"):
                resolve(commit, "v0.2.1-alpha.2")
            with self.assertRaisesRegex(ValueError, "Cargo.lock"):
                resolve("HEAD")

    def test_addon_uses_committed_payload_and_refuses_replacement(self):
        with TemporaryDirectory() as tmp, chdir(tmp):
            git("init", "-q", "--object-format=sha256", "-b", "main")
            pkg = 'name = "xumi"\nversion = "0.2.1-alpha.2"\n'
            Path("Cargo.toml").write_text("[package]\n" + pkg)
            Path("Cargo.lock").write_text("[[package]]\n" + pkg)
            root = Path("integrations/xmake")
            names = ("addon.lua", "README.md", "LICENSE", "NOTICE", "rules/xumi/xmake.lua",
                     "modules/design.lua", "toolchains/xumi/xmake.lua", "templates/xumi/console/tests/blink.jsonl")
            for name in (*names, "tests/test.lua", "xumi"):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(name)
            git("add", ".")
            git("commit", "-qm", "addon")
            release = resolve("HEAD")
            filename = "xumi-xmake-addon.tar.gz"
            self.assertEqual(release.archives, (release.kit, release.materials, filename))
            self.assertEqual(release.describe()["addon"], filename)
            first, second = Path("first", filename), Path("second", filename)
            addon.write(release, first)
            (root / "addon.lua").write_text("changed outside Git")
            addon.write(release, second)
            self.assertEqual(first.read_bytes(), second.read_bytes())
            with self.assertRaises(FileExistsError):
                addon.write(release, first)
            blob = first.read_bytes()
            members = read_members(blob)
            self.assertEqual(members, {"xumi-xmake-addon/" + name: name.encode() for name in names})
            addon.check(release, blob)
            del members["xumi-xmake-addon/NOTICE"]
            with self.assertRaisesRegex(ValueError, "addon differs"):
                addon.check(release, archive(members))
