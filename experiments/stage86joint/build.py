"""Combine frozen experimental sources, keeping both Project publication points."""
import argparse
from difflib import SequenceMatcher
import json
from pathlib import Path
import subprocess

from xdl_tools.coverage import require
from xdl_tools.project import digest
from ..stage72 import encode
from ..stage74probe import replace_once
from ..stage86bounded import PATCH
from ..stage86phases.build import binary
from ..stage87cold import HERE as COLD
from ..stage87decode.build import DECIMAL, ORIGINAL
from ..stage88generate.build import compile_tree, extract, REV, source
from . import HERE


def merge(base, bounded, replay):
    # The two experiments both insert fields next to previous and publish
    # just before storing the successful snapshot. No context fuzz allowed.
    anchors = ["    previous: Option<Build>,\n",
               "        let old = self.previous.as_ref();\n",
               "        self.previous = Some(result.clone());\n"]
    old, new = [text.splitlines(keepends=True) for text in (base, replay)]
    changes = [row for row in SequenceMatcher(None, old, new, autojunk=False).get_opcodes()
               if row[0] != "equal"]
    for n, (anchor, edit) in enumerate(zip(anchors, changes, strict=True)):
        op, i, j, a, b = edit
        require(op == "insert" and i == j and old[i if n == 2 else i-1] == anchor,
                "unexpected edit to Project")
        block = "".join(new[a:b])
        bounded = replace_once(bounded, anchor, block + anchor if n == 2 else anchor + block)
    return bounded


def build(root):
    require((HERE.parents[1] / "target").resolve() in root.parents, "use a new path under target/")
    root.mkdir(parents=True)
    extract(root, "B")
    project = root / "src/project.rs"
    base = project.read_text()
    prior = json.loads((COLD / "builds.json").read_bytes())["builds"]["fast"]
    subprocess.run(["patch", "-p1", "--fuzz=0"], cwd=root,
                   input=(COLD / "reuse.patch").read_bytes(), check=True)
    vec = root / "src/vectors.rs"
    vec.write_text(replace_once(vec.read_text(), ORIGINAL, DECIMAL))
    require(digest(project) == prior["project"] and digest(vec) == prior["vectors"], "wrong 87d")
    replay = project.read_text()
    project.write_text(base)
    subprocess.run(["patch", "-p1", "--fuzz=0"], cwd=root, input=PATCH.read_bytes(), check=True)
    for path, expected in json.loads(PATCH.with_name("build.json").read_bytes())["changed"].items():
        require(digest(root / path) == expected, "wrong 86d")
    project.write_text(merge(base, project.read_text(), replay))
    compile_tree(root)
    info = dict(commit=REV, sources=source(root), project=digest(project), compiler=digest(binary(root)))
    (root / "joint.json").write_bytes(encode(info))
    print(info)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    build(cli.parse_args().root.resolve())
