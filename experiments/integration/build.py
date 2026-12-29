"""Rebuild the actual repository revisions without applying experiment patches."""
import argparse
import io
import json
from pathlib import Path
import subprocess
import tarfile

from xdl_tools.coverage import require
from ..stage72 import encode
from ..stage74 import digest
from ..stage88generate.build import BUILD, FLAGS, REV, binary, compile_tree, source
from ..stage88release import STATIC
from . import HERE, RECEIPT

COMMIT = "2cebb527c6fe2b347924a168831f4a0ab1e355375deae6ae91d4ec19222c4739"


def identity(root):
    info = dict(commit=COMMIT, sources={k: source(root / k) for k in "AB"},
                programs={k: digest(binary(root, k)) for k in "AB"}, command=BUILD, flags=FLAGS,
                rust=subprocess.check_output(["rustc", "-Vv"], text=True))
    require(info["programs"]["A"] == STATIC, "RC2 differs from installed program")
    for role in "AB":
        elf = subprocess.check_output(["readelf", "-d", "-l", binary(root, role)])
        require(b"INTERP" not in elf and b"NEEDED" not in elf, "dynamic dependency")
    if RECEIPT.exists():
        require(info == json.loads(RECEIPT.read_bytes()), "different sources, toolchain or programs")
    return info


def build(root):
    require((HERE.parents[1] / "target").resolve() in root.parents, "use a fresh directory under target/")
    root.mkdir(parents=True)
    for role, commit in (("A", REV), ("B", COMMIT)):
        archive = subprocess.check_output(["git", "archive", commit, "Cargo.toml", "Cargo.lock",
                                           "build.rs", "src", "examples/*.rs"])
        tree = root / role
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(tree, filter="data")
        compile_tree(tree)
    (root / "build.json").write_bytes(encode(identity(root)))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("work", type=Path)
    build(cli.parse_args().work.resolve())
