"""Combine frozen experimental sources, keeping both Project publication points."""
import argparse
from difflib import SequenceMatcher
import json
from pathlib import Path
import subprocess

from xumi_tools.coverage import require
from xumi_tools.project import digest
from ..stage72 import encode
from ..stage74probe import replace_once
from ..stage86bounded import PATCH
from ..stage86phases.build import binary
from ..stage87cold import HERE as COLD
from ..stage87decode.build import DECIMAL, ORIGINAL
from ..stage88generate.build import compile_tree, extract, REV, source
from . import HERE


def merge(base, bounded, replay, revision):
    # Compute both edits against the unmodified file. Keep the original
    # field order in each frozen binary. Only the first trial inserted
    # its argument maps before the cones. The second adds an enum after
    # the end of Project and has to insert the cones first.
    old = base.splitlines(keepends=True)
    edits = []
    for variant in (bounded, replay):
        new = variant.splitlines(keepends=True)
        for op, i, j, a, b in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
            if op != "equal":
                block = new[a:b]
                first_fields = (revision == "first" and variant == replay
                                and "    overrides: Params,\n" in block)
                edits.append((i, j, not first_fields, block))
    out, start = [], 0
    for i, j, _, content in sorted(edits, key=lambda row: row[:3]):
        require(i >= start, "overlapping Project edits")
        out.extend(old[start:i])
        out.extend(content)
        start = j
    return "".join(out + old[start:])


def build(root, revision):
    cold = COLD if revision == "first" else COLD / "bounded"
    require((HERE.parents[1] / "target").resolve() in root.parents, "use a new path under target/")
    root.mkdir(parents=True)
    extract(root, "B")
    project = root / "src/project.rs"
    base = project.read_text()
    prior = json.loads((cold / "builds.json").read_bytes())["builds"]["fast"]
    subprocess.run(["patch", "-p1", "--fuzz=0"], cwd=root,
                   input=(cold / "reuse.patch").read_bytes(), check=True)
    vec = root / "src/vectors.rs"
    vec.write_text(replace_once(vec.read_text(), ORIGINAL, DECIMAL))
    require(digest(project) == prior["project"] and digest(vec) == prior["vectors"], "wrong 87d")
    replay = project.read_text()
    project.write_text(base)
    subprocess.run(["patch", "-p1", "--fuzz=0"], cwd=root, input=PATCH.read_bytes(), check=True)
    for path, expected in json.loads(PATCH.with_name("build.json").read_bytes())["changed"].items():
        require(digest(root / path) == expected, "wrong 86d")
    project.write_text(merge(base, project.read_text(), replay, revision))
    compile_tree(root)
    info = dict(commit=REV, sources=source(root), project=digest(project), compiler=digest(binary(root)))
    frozen = HERE / ("joint.json" if revision == "first" else "bounded.json")
    require(info == json.loads(frozen.read_bytes()), "joint build differs from registered release flags")
    (root / "joint.json").write_bytes(encode(info))
    print(info)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("--revision", choices=("first", "bounded"), default="bounded")
    args = cli.parse_args()
    build(args.root.resolve(), args.revision)
