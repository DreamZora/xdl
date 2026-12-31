"""Build both isolated changes together and bind the executable to their sources."""
import argparse
import json
from pathlib import Path
import subprocess

from xumi_tools.coverage import require
from xumi_tools.project import digest
from ..stage72 import encode
from ..stage86first import PATCH
from ..stage86phases.build import binary
from ..stage88generate.build import REV, compile_tree, source
from ..stage88guard.build import extract
from . import GUARD, HERE


def build(root):
    require((HERE.parents[1] / "target").resolve() in root.parents, "use a new directory under target/")
    original = json.loads(PATCH.with_name("build.json").read_bytes())
    root.mkdir(parents=True)
    extract(root, "B")
    subprocess.run(["patch", "--batch", "--fuzz=0", "-p1"], cwd=root, input=PATCH.read_bytes(), check=True)
    require(original["commit"] == REV and original["patch"] == digest(PATCH) and
            all(digest(root / k) == h for k, h in original["changed"].items()), "changed session code")
    compile_tree(root)
    elf = subprocess.check_output(["readelf", "-d", "-l", binary(root)])
    require(b"INTERP" not in elf and b"NEEDED" not in elf, "dynamic dependencies")
    info = dict(compiler=digest(binary(root)), commit=REV, sources=source(root),
                project=digest(root / "src/project.rs"), guard=digest(GUARD), session=digest(PATCH))
    if (HERE / "joint.json").is_file():
        require(info == json.loads((HERE / "joint.json").read_bytes()), "different executable or sources")
    (root / "joint.json").write_bytes(encode(info))
    print(info)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("work", type=Path)
    build(cli.parse_args().work.resolve())
