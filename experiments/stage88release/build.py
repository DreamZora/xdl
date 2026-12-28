"""Recreate static binaries in separate Cargo trees with the stage 18 release flags."""
import argparse
import io
import os
from pathlib import Path
import subprocess
import tarfile

from ..stage72 import TARGET, encode
from ..stage74 import digest
from ..stage74.report import require
from ..stage88stream import SOURCES
from ..stage88stream.__main__ import source
from . import HERE, REV, STATIC, TRIAL

PATCH = HERE.parent / "stage88stream/stream.patch"
BUILD = ["cargo", "build", "--offline", "--release", "--locked", "--bin", "xdl",
         "--target", TARGET, "-j4"]


def binary(root, role):
    return root / role / "target" / TARGET / "release/xdl"


def identity(root):
    sources = {k: source(root / k) for k in "AB"}
    programs = {k: digest(binary(root, k)) for k in "AB"}
    require(sources == SOURCES and programs == dict(A=STATIC, B=TRIAL), "unexpected build")
    for key in programs:
        info = subprocess.check_output(["readelf", "-d", "-l", binary(root, key)],
                                       env=dict(os.environ, LC_ALL="C"))
        require(b"NEEDED" not in info and b"INTERP" not in info, "dynamic dependency")
    return dict(commit=REV, sources=sources, programs=programs, patch=digest(PATCH),
                command=BUILD, flags="-C target-feature=+crt-static --remap-path-prefix={root}=.",
                rust=subprocess.check_output(["rustc", "-Vv"], text=True))


def build(root, installed):
    require(digest(installed) == STATIC, "wrong installed RC2")
    root.mkdir(parents=True)
    archive = subprocess.check_output(["git", "archive", REV, "Cargo.toml", "Cargo.lock",
                                       "build.rs", "src", "examples/*.rs"])
    for key in "BA":
        tree = root / key
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(tree, filter="data")
        if key == "B":
            subprocess.run(["patch", "-p1", "--fuzz=0"], input=PATCH.read_bytes(), cwd=tree, check=True)
        require(source(tree) == SOURCES[key], "source mismatch")
        env = dict(os.environ, CARGO_TARGET_DIR=str(tree / "target"),
                   RUSTFLAGS=f"-C target-feature=+crt-static --remap-path-prefix={tree}=.")
        env.pop("CARGO_ENCODED_RUSTFLAGS", None)
        subprocess.run(BUILD, cwd=tree, env=env, check=True)
        print(key, binary(root, key), digest(binary(root, key)), flush=True)
    require(binary(root, "A").read_bytes() == installed.read_bytes(), "static RC2 mismatch")
    receipt = identity(root)
    (root / "build.json").write_bytes(encode(receipt))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("installed", type=Path)
    opts = cli.parse_args()
    build(opts.root.resolve(), opts.installed)
