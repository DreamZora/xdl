"""Resolve canonical release names from one committed Cargo manifest and lock."""
from dataclasses import dataclass
import re
import subprocess
import tomllib

from experiments.release_bom import LAST_XDL
from experiments.stage18.source import cargo, contents, revision
from experiments.stage72 import require
from .addon import name_at

NUMBER = r"(?:0|[1-9][0-9]*)"
VERSION = re.compile(rf"({NUMBER}\.{NUMBER}\.{NUMBER})(?:-(alpha|beta|rc)\.({NUMBER}))?")
SUFFIX = {"alpha": "a", "beta": "b", "rc": "-rc."}


@dataclass(frozen=True)
class Release:
    commit: str
    version: str
    tag: str
    channel: str
    compiler: str
    addon: str | None = None

    @property
    def source_suffix(self):
        return ".xdl" if self.compiler == "xdl" else ".xum"

    @property
    def kit(self):
        return f"{self.compiler}-{self.tag[1:]}-linux-x86_64.tar.gz"

    @property
    def materials(self):
        return self.kit.replace(".tar.gz", "-materials.tar.gz")

    @property
    def archives(self):
        names = (self.kit, self.materials)
        return (*names, self.addon) if self.addon else names

    def describe(self):
        plan = dict(commit=self.commit, version=self.version, tag=self.tag, channel=self.channel,
                    prerelease=self.channel != "stable", kit=self.kit, materials=self.materials)
        if self.addon:
            plan["addon"] = self.addon
        return plan


def from_cargo(commit, package, locked, *, addon=None):
    version = package["version"]
    compiler = package["name"]
    if compiler == "xdl":
        legacy = subprocess.run(["git", "--no-replace-objects", "merge-base", "--is-ancestor", commit, LAST_XDL])
        require(legacy.returncode == 0, "XDL release needs its original pre-rename revision and full history")
    else:
        require(compiler == "xumi", "Cargo.toml must name the xumi package")
    versions = [row["version"] for row in locked if row["name"] == compiler]
    require(versions == [version], f"Cargo.toml {compiler} {version} disagrees with Cargo.lock: {versions}")
    match = VERSION.fullmatch(version)
    require(match, f"unsupported release version {version!r}: use X.Y.Z or X.Y.Z-(alpha|beta|rc).N")
    base, channel, number = match.groups()
    suffix = SUFFIX[channel] + number if channel else ""
    return Release(commit, version, f"v{base}{suffix}", channel or "stable", compiler, addon)


def resolve(ref, expected_tag=None):
    commit = revision(ref)
    locked = tomllib.loads(contents(commit, "Cargo.lock").decode())
    package = cargo(commit)["package"]
    release = from_cargo(commit, package, locked["package"], addon=name_at(commit, package["name"]))
    if expected_tag is not None:
        require(expected_tag == release.tag,
                f"expected tag {release.tag} for {release.compiler} {release.version}, got {expected_tag!r}")
    return release
