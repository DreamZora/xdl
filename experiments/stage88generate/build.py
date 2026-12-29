"""Rebuild the unmodified RC2 and the combined two patches separately."""
import argparse
import io
import os
from pathlib import Path
import subprocess
import tarfile

from ..stage72 import encode
from ..stage74 import digest
from ..stage74.report import require
from ..stage88release import REV
from ..stage88release.build import binary, BUILD, PATCH as VERIFY
from ..stage88stream.__main__ import source
from . import PATCH, PROGRAMS, SOURCES

FLAGS = "-C target-feature=+crt-static --remap-path-prefix={root}=."


def identity(root):
    sources = {k: source(root / k) for k in PROGRAMS}
    programs = {k: digest(binary(root, k)) for k in PROGRAMS}
    require(sources == SOURCES and programs == PROGRAMS, "wrong 88d source or program")
    for k in PROGRAMS:
        elf = subprocess.check_output(["readelf", "-d", "-l", binary(root, k)],
                                      env=dict(os.environ, LC_ALL="C"))
        require(b"NEEDED" not in elf and b"INTERP" not in elf, "dynamic dependency")
    return dict(commit=REV, sources=sources, programs=programs, patch=digest(PATCH),
                verifier=digest(VERIFY), command=BUILD, flags=FLAGS,
                rust=subprocess.check_output(["rustc", "-Vv"], text=True))


def extract(tree, k):
    archive = subprocess.check_output(["git", "archive", REV, "Cargo.toml", "Cargo.lock",
                                       "build.rs", "src", "examples/*.rs"])
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(tree, filter="data")
    if k == "B":
        for path in (VERIFY, PATCH):
            subprocess.run(["patch", "-p1", "--fuzz=0"], cwd=tree, input=path.read_bytes(), check=True)
    require(source(tree) == SOURCES[k], "changed input tree")


def compile_tree(tree):
    env = dict(os.environ, CARGO_TARGET_DIR=str(tree / "target"), RUSTFLAGS=FLAGS.format(root=tree))
    env.pop("CARGO_ENCODED_RUSTFLAGS", None)
    subprocess.run(BUILD, cwd=tree, env=env, check=True)


def confirm(root, installed):
    require(binary(root, "A").read_bytes() == installed.read_bytes(), "RC2 package mismatch")
    receipt = identity(root)
    with (root / "build.json").open("xb") as out:
        out.write(encode(receipt))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("installed", type=Path)
    opts = cli.parse_args()
    root = opts.root.resolve()
    root.mkdir(parents=True)
    for k in PROGRAMS:
        extract(root / k, k)
        compile_tree(root / k)
    confirm(root, opts.installed)
