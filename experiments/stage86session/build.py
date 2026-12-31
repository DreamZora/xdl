"""Reproduce the three-file trial and verify each part of the composition."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from xumi_tools.coverage import require
from xumi_tools.project import digest
from ..stage86joint import HERE as JOINT
from ..stage86bounded import HERE as DEPENDENCIES
from ..stage86reuse.build import build
from ..stage87cold.report import SECOND
from . import CHANGES, HERE, PATCH


def confirm(root):
    info = json.loads((root / "build.json").read_bytes())
    changed = info["changed"]
    require(changed == {p: digest(root / p) for p in CHANGES}, "wrong source files")
    require(changed["src/project.rs"] == json.loads((JOINT / "bounded.json").read_bytes())["project"],
            "wrong project combination")
    bounded = json.loads((DEPENDENCIES / "build.json").read_bytes())
    graph = "src/project/connections.rs"
    require(changed[graph] == bounded["changed"][graph] and bounded["commit"] == info["commit"],
            "wrong summary implementation")
    formatted = (root / "src/vectors.rs").read_text()
    token = """T::from(BigUint::from(
                                raw.parse::<u64>().map_err(de::Error::custom)?,
                            ))"""
    require(formatted.count(token) == 1, "unexpected decoder")
    original = formatted.replace(token, "T::from(BigUint::from(raw.parse::<u64>().map_err(de::Error::custom)?))")
    decoder = json.loads((SECOND / "builds.json").read_bytes())["builds"]["fast"]["vectors"]
    require(sha256(original.encode()).hexdigest() == decoder, "changed decoder")
    if (HERE / "build.json").exists():
        require(info == json.loads((HERE / "build.json").read_bytes()), "different rebuild")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("work", type=Path)
    folder = cli.parse_args().work.resolve()
    build(folder, PATCH, changes=CHANGES)
    confirm(folder)
