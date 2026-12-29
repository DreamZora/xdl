"""Run the original CLI controls on the 88d candidate and the RC2 release."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage74.report import require
from ..stage83edge.__main__ import collect as difference, review
from ..stage88map import edges, SYSTEMS
from ..stage88release.prepare import check_system, save
from ..stage88stream.ram import check_ram
from .build import binary, identity


def prepare(root):
    receipt = identity(root)
    require(json.loads((root / "build.json").read_bytes()) == receipt, "wrong compiler")
    programs = [binary(root, k) for k in "AB"]
    with TemporaryDirectory() as tmp:
        controls = difference(*programs, Path(tmp))
        review(controls)
    data = dict(build=receipt, edges=controls, pair=edges.check(programs), ram=check_ram(programs),
                systems={})
    print("CLI controls passed", flush=True)
    folder = root / "systems"
    folder.mkdir()
    for name in SYSTEMS:
        data["systems"][name] = check_system(name, folder / name, programs)
        print(name, "controls passed", flush=True)
    require(identity(root) == receipt, "changed programs")
    save(root / "controls.json.gz", data)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    prepare(cli.parse_args().root.resolve())
