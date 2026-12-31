"""Rebuild the actual repository revisions without applying experiment patches."""
import argparse
import io
import json
from pathlib import Path
import subprocess
import tarfile

from xumi_tools.coverage import require
from ..stage72 import encode
from ..stage74 import digest
from ..stage88generate.build import BUILD, FLAGS, REV, binary, compile_tree, source
from ..stage88release import STATIC
from . import HERE, RECEIPT

COMMIT = "2cebb527c6fe2b347924a168831f4a0ab1e355375deae6ae91d4ec19222c4739"


PRODUCTION = "61333101735004abb11efae199e3e08866f8fef3dba1a5a4acd2bdb0424829cd"
FINAL = HERE / "production.json"


def identity(root, *, production=False):
    info = dict(commit=PRODUCTION if production else COMMIT, sources={k: source(root / k) for k in "AB"},
                programs={k: digest(binary(root, k)) for k in "AB"}, command=BUILD, flags=FLAGS,
                rust=subprocess.check_output(["rustc", "-Vv"], text=True))
    require(info["programs"]["A"] == STATIC, "RC2 differs from installed program")
    for role in "AB":
        elf = subprocess.check_output(["readelf", "-d", "-l", binary(root, role)])
        require(b"INTERP" not in elf and b"NEEDED" not in elf, "dynamic dependency")
    frozen = FINAL if production else RECEIPT
    if frozen.exists():
        require(info == json.loads(frozen.read_bytes()), "different sources, toolchain or programs")
    return info


def build(root, *, production=False):
    require((HERE.parents[1] / "target").resolve() in root.parents, "use a fresh directory under target/")
    root.mkdir(parents=True)
    for role, commit in (("A", REV), ("B", PRODUCTION if production else COMMIT)):
        archive = subprocess.check_output(["git", "archive", commit, "Cargo.toml", "Cargo.lock",
                                           "build.rs", "src", "examples/*.rs"])
        tree = root / role
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(tree, filter="data")
        compile_tree(tree)
    (root / "build.json").write_bytes(encode(identity(root, production=production)))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("work", type=Path)
    cli.add_argument("--production", action="store_true")
    args = cli.parse_args()
    build(args.work.resolve(), production=args.production)
