"""Emit one stderr line per Project::build_inner dispatch in a separate static build."""
import argparse
import json
from pathlib import Path
from shutil import copy2, copytree

from ..stage72 import encode, require
from ..stage74probe import digest, replace_once
from ..stage86phases.build import binary
from ..stage88generate.build import compile_tree
from ..stage88stream.__main__ import source


def instrument(text):
    # Mark the actual early return, not the later simulation plan selection.
    text = replace_once(text, "let mut result = hit.clone();",
                        'eprintln!("hit");\n            let mut result = hit.clone();')
    # A partial override is recorded as ineligible after successful publication.
    # Its first use after a different, eligible snapshot is a normal miss.
    return replace_once(text, "let mut next = Build {", """if old.is_none() {
            eprintln!("cold");
        } else if matches!(self.replay, ReplayArgs::Ineligible) || !sources.libraries.is_empty() {
            eprintln!("ineligible");
        } else {
            eprintln!("miss");
        }
        let mut next = Build {""")


def build(work, out):
    target = Path(__file__).resolve().parents[2] / "target"
    require(target.resolve() in out.parents and not out.is_relative_to(work),
            "use a fresh sibling directory under target/")
    receipt = json.loads((work / "build.json").read_bytes())
    baseline = digest(binary(work))
    require(baseline == receipt["compiler"] and
            all(digest(work / p) == sha for p, sha in receipt["changed"].items()),
            "changed baseline program or source")
    original = source(work)
    out.mkdir(parents=True)
    for name in ("Cargo.toml", "Cargo.lock", "build.rs"):
        copy2(work / name, out / name)
    for name in ("src", "examples"):
        copytree(work / name, out / name)
    require(source(out) == original, "copy differs")
    project = out / "src/project.rs"
    before = digest(project)
    project.write_text(instrument(project.read_text()))
    compile_tree(out)
    copy2(binary(out), out / "probe")
    require(digest(binary(work)) == baseline and source(work) == original, "baseline changed")
    record = dict(baseline=baseline, source=before, instrumented=digest(project),
                  probe=digest(out / "probe"))
    (out / "probe.json").write_bytes(encode(record))
    return record


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("work", type=Path)
    cli.add_argument("out", type=Path)
    args = cli.parse_args()
    print(build(args.work.resolve(), args.out.resolve()))
