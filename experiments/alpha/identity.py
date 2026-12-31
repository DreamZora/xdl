"""Resolve canonical release names from one committed Cargo manifest and lock."""
from dataclasses import dataclass
import re
import tomllib

from experiments.stage18.source import cargo, contents, revision
from experiments.stage72 import require

NUMBER = r"(?:0|[1-9][0-9]*)"
VERSION = re.compile(rf"({NUMBER}\.{NUMBER}\.{NUMBER})(?:-(alpha|beta|rc)\.({NUMBER}))?")
SUFFIX = {"alpha": "a", "beta": "b", "rc": "-rc."}


@dataclass(frozen=True)
class Release:
    commit: str
    version: str
    tag: str
    channel: str

    @property
    def kit(self):
        return f"xdl-{self.tag[1:]}-linux-x86_64.tar.gz"

    @property
    def materials(self):
        return self.kit.replace(".tar.gz", "-materials.tar.gz")

    def describe(self):
        return dict(commit=self.commit, version=self.version, tag=self.tag, channel=self.channel,
                    prerelease=self.channel != "stable", kit=self.kit, materials=self.materials)


def from_cargo(commit, package, locked):
    version = package["version"]
    require(package["name"] == "xdl", "Cargo.toml must name the xdl package")
    versions = [row["version"] for row in locked if row["name"] == "xdl"]
    require(versions == [version], f"Cargo.toml xdl {version} disagrees with Cargo.lock: {versions}")
    match = VERSION.fullmatch(version)
    require(match, f"unsupported release version {version!r}: use X.Y.Z or X.Y.Z-(alpha|beta|rc).N")
    base, channel, number = match.groups()
    suffix = SUFFIX[channel] + number if channel else ""
    return Release(commit, version, f"v{base}{suffix}", channel or "stable")


def resolve(ref, expected_tag=None):
    commit = revision(ref)
    locked = tomllib.loads(contents(commit, "Cargo.lock").decode())
    release = from_cargo(commit, cargo(commit)["package"], locked["package"])
    if expected_tag is not None:
        require(expected_tag == release.tag,
                f"expected tag {release.tag} for xdl {release.version}, got {expected_tag!r}")
    return release
