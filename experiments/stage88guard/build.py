"""Rebuild 88f, checking both the frozen 88e source and the uninstrumented binary."""
import argparse
import os
from pathlib import Path
import subprocess

from ..stage72 import encode
from ..stage74 import digest
from ..stage74.report import require
from ..stage82delivery import read
from ..stage88verify import HERE as BASE
from ..stage88verify.build import binary, compile_tree, source, extract as previous
from ..stage88verify.review import validate
from . import PATCH, PROGRAMS, SOURCES


def extract(tree, role):
    previous(tree, "B")
    if role == "B":
        subprocess.run(["patch", "-p1", "--fuzz=0"], input=PATCH.read_bytes(), cwd=tree, check=True)
    require(source(tree) == SOURCES[role], "wrong 88f source")


def baseline():
    controls = read(BASE / "results/controls.json.gz")
    validate(controls)
    controls["build"].update(programs=PROGRAMS, sources=SOURCES, guard=digest(PATCH))
    controls["edges"]["programs"] = list(PROGRAMS.values())
    return controls


def identity(root):
    receipt = baseline()["build"]
    for k in PROGRAMS:
        exe = binary(root, k)
        require(digest(exe) == PROGRAMS[k] and source(root / k) == SOURCES[k], "wrong program")
        info = subprocess.check_output(["readelf", "-d", "-l", exe], env=dict(os.environ, LC_ALL="C"))
        require(b"NEEDED" not in info and b"INTERP" not in info, "dynamic dependency")
    require(subprocess.check_output(["rustc", "-Vv"], text=True) == receipt["rust"], "toolchain")
    return receipt


def confirm(root):
    with (root / "build.json").open("xb") as handle:
        handle.write(encode(identity(root)))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    root = cli.parse_args().root.resolve()
    root.mkdir(parents=True)
    for k in PROGRAMS:
        extract(root / k, k)
        compile_tree(root / k)
    confirm(root)
