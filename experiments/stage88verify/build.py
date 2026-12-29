"""Apply the frozen 88d changes to both programs, then patch only B."""
import argparse
import os
from pathlib import Path
import subprocess

from ..stage72 import encode
from ..stage74 import digest
from ..stage74.report import require
from ..stage88generate import PATCH as GENERATE
from ..stage88generate.build import BUILD, FLAGS, REV, VERIFY, binary, compile_tree, source
from ..stage88generate.build import extract as previous
from . import PATCH, PROGRAMS, SOURCES


def extract(tree, role):
    previous(tree, "B")
    if role == "B":
        subprocess.run(["patch", "-p1", "--fuzz=0"], cwd=tree, input=PATCH.read_bytes(), check=True)
    require(source(tree) == SOURCES[role], "changed source")


def identity(root):
    sources = {k: source(root / k) for k in PROGRAMS}
    programs = {k: digest(binary(root, k)) for k in PROGRAMS}
    require(sources == SOURCES and programs == PROGRAMS, "wrong 88e source or program")
    for k in PROGRAMS:
        elf = subprocess.check_output(["readelf", "-d", "-l", binary(root, k)],
                                      env=dict(os.environ, LC_ALL="C"))
        require(b"NEEDED" not in elf and b"INTERP" not in elf, "dynamic dependency")
    return dict(commit=REV, sources=sources, programs=programs, patch=digest(GENERATE),
                verifier=digest(VERIFY), compact=digest(PATCH), command=BUILD, flags=FLAGS,
                rust=subprocess.check_output(["rustc", "-Vv"], text=True))


def confirm(root):
    with (root / "build.json").open("xb") as out:
        out.write(encode(identity(root)))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    root = cli.parse_args().root.resolve()
    root.mkdir(parents=True)
    for k in PROGRAMS:
        extract(root / k, k)
        compile_tree(root / k)
    confirm(root)
