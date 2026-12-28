"""Swap only the three simulator sources between two independently rebuilt kits."""
import argparse
import io
import os
from pathlib import Path
import shutil
import subprocess
import tarfile

from ..stage72 import TARGET, encode, require
from ..stage74probe import digest
from . import COMMITS
from .report import baseline

SIM = ("src/sim.rs", "src/sim/events.rs", "src/sim/word.rs")


def extract(root, commit, *files):
    archive = subprocess.check_output(["git", "archive", commit, *files])
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(root, filter="data")


def build(out):
    out.mkdir(parents=True)
    _, programs = baseline()
    records = {}
    for k, commit in COMMITS.items():
        root = out / k
        root.mkdir()
        extract(root, commit, "Cargo.toml", "Cargo.lock", "build.rs", "src", "examples/*.rs")
        env = dict(os.environ, CARGO_TARGET_DIR=str(root / "target"),
                   RUSTFLAGS=f"-C target-feature=+crt-static --remap-path-prefix={root}=.")
        env.pop("CARGO_ENCODED_RUSTFLAGS", None)
        for sim in (k, "test" if k == "base" else "base"):
            if sim != k:
                for p in SIM:
                    (root / p).unlink()
                extract(root, COMMITS[sim], *SIM)
                # Git archives retain commit times. Cargo must see the swapped files.
                for p in SIM:
                    (root / p).touch()
            subprocess.run(["cargo", "build", "--offline", "--release", "--locked", "--bin", "xdl",
                            "--target", TARGET, "-j2"], cwd=root, env=env, check=True)
            exe = out / (k + "-" + sim)
            shutil.copy2(root / "target" / TARGET / "release/xdl", exe)
            if sim == k:
                require(digest(exe) == programs[k], f"rebuild differs for {k}")
            else:
                require(digest(exe) not in programs.values(), f"swap failed for {k}")
            records[exe.name] = dict(outer=commit, sim=COMMITS[sim], compiler=digest(exe),
                                     files={p: digest(root / p) for p in SIM})
            (out / "cross.json").write_bytes(encode(records))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("out", type=Path)
    build(cli.parse_args().out.resolve())
