"""Build the first-diagnostic trial and check that only project selection changed since 86e."""
import argparse
import json
from pathlib import Path

from xumi_tools.coverage import require
from xumi_tools.project import digest
from ..stage86phases.build import binary
from ..stage86reuse.build import build
from ..stage86session import HERE as SESSION
from . import CHANGES, HERE, PATCH


def confirm(root):
    info = json.loads((root / "build.json").read_bytes())
    previous = json.loads((SESSION / "build.json").read_bytes())
    require(info["changed"] == {p: digest(root / p) for p in CHANGES}, "wrong source files")
    require(info["compiler"] == digest(binary(root)) and info["patch"] == digest(PATCH), "different trial")
    require(info["commit"] == previous["commit"] and info["rustc"] == previous["rustc"], "different base")
    for path, sha in previous["changed"].items():
        require((info["changed"][path] != sha) == (path == "src/project.rs"), "unexpected change")
    if (HERE / "build.json").exists():
        require(info == json.loads((HERE / "build.json").read_bytes()), "different rebuild")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("work", type=Path)
    folder = cli.parse_args().work.resolve()
    build(folder, PATCH, changes=CHANGES)
    confirm(folder)
