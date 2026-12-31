"""The optional Xmake integration is a separate source archive, not part of the compiler."""
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from experiments.release_bom import safe
from experiments.stage72 import archive, read_members, require
from experiments.stage103.delivery import extract

SOURCE = "integrations/xmake"
PAYLOAD = ("addon.lua", "modules", "rules", "templates", "toolchains", "README.md", "LICENSE", "NOTICE")


def name_at(commit, compiler):
    # Historical releases predate both the integration and its packaging contract.
    paths = subprocess.check_output(["git", "ls-tree", "--name-only", commit, "--", SOURCE,
                                     "experiments/alpha/addon.py"])
    return f"{compiler}-xmake-addon.tar.gz" if paths else None


def files(release):
    require(release.addon, "this revision predates the Xmake addon")
    root = release.addon.removesuffix(".tar.gz")
    with TemporaryDirectory() as tmp:
        tree = Path(tmp)
        extract(f"{release.commit}:{SOURCE}", tree, *PAYLOAD)
        result = {}
        for path in tree.rglob("*"):
            require(not path.is_symlink(), f"symlink in addon: {path.relative_to(tree)}")
            if path.is_file():
                result[f"{root}/{path.relative_to(tree).as_posix()}"] = path.read_bytes()
    safe(result)
    return result


def write(release, dest):
    blob = archive(files(release))
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("xb") as stream:
        stream.write(blob)


def check(release, blob):
    require(read_members(blob) == files(release), "Xmake addon differs from the source revision")
