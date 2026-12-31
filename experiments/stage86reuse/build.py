"""Build the opt-in experiment in an empty directory under target/."""
import argparse
import io
import os
from pathlib import Path
import subprocess
import tarfile

from xumi_tools.coverage import require
from xumi_tools.project import digest
from ..stage72 import TARGET, encode
from ..stage86phases import COMMIT
from ..stage86phases.build import binary
from . import HERE, CHANGES, PATCH


def build(root, patch=PATCH, *, changes=CHANGES):
    target = (HERE.parents[1] / "target").resolve()
    require(target in root.parents, "use a fresh subdirectory of target/")
    root.mkdir(parents=True)
    archive = subprocess.check_output(["git", "archive", COMMIT, "Cargo.toml", "Cargo.lock",
                                       "build.rs", "src", "examples/*.rs"])
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(root, filter="data")
    subprocess.run(["patch", "--batch", "--fuzz=0", "-p1"], input=patch.read_bytes(), cwd=root, check=True)
    env = dict(os.environ, CARGO_TARGET_DIR=str(root / "target"),
               RUSTFLAGS=f"-C target-feature=+crt-static --remap-path-prefix={root}=.")
    env.pop("CARGO_ENCODED_RUSTFLAGS", None)
    subprocess.run(["cargo", "build", "--offline", "--release", "--locked", "--bin", "xdl",
                    "--target", TARGET, "-j4"], cwd=root, env=env, check=True)
    info = dict(commit=COMMIT, patch=digest(patch), changed={p: digest(root/p) for p in changes},
                compiler=digest(binary(root)), rustc=subprocess.check_output(["rustc", "-Vv"], text=True))
    (root / "build.json").write_bytes(encode(info))
    print(info)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("work", type=Path)
    build(cli.parse_args().work.resolve())
