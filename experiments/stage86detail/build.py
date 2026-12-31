"""Add hot-edit clock boundaries to a new stage 86b probe under target/."""
import argparse
import os
from pathlib import Path
import subprocess

from xumi_tools.project import digest
from ..stage72 import TARGET, encode
from ..stage74probe import replace_once
from ..stage86phases import COMMIT
from ..stage86phases.build import binary, prepare
from . import EXTRA, ORIGINAL, PHASES

# Before/after zero-sized fields observe Rust's normal declaration-order drops.
# No take(), early destruction of a plan, or replacement of the Arc graph.
DROP_CLOCK = """
#[derive(Debug)]
pub struct Switch<const NEXT: usize>;
impl<const NEXT: usize> Drop for Switch<NEXT> {
    fn drop(&mut self) {
        enter(NEXT);
    }
}
"""

EDITS = {
    "src/project.rs": (
        ("let clean = old.map(|b| next.unchanged(b)).unwrap_or_default();",
         """let clean = old.map(|b| {
            phases::enter(phases::PROPAGATE);
            next.unchanged(b)
        }).unwrap_or_default();"""),
        ("self.previous = Some(result.clone());",
         """let cones = walk.cones;
        let published = Some(result.clone());
        if self.previous.is_some() {
            phases::enter(phases::RETIRE);
            self.previous = published;
            phases::enter(phases::PUBLISH);
        } else {
            self.previous = published;
        }
        if !cones.is_empty() {
            phases::enter(phases::DROP_CONES);
            drop(cones);
            phases::enter(phases::PUBLISH);
        }"""),
        ("pub struct Definition {",
         "pub struct Definition {\n    _begin: phases::Switch<{ phases::DROP_DEF }>,"),
        ("pub(crate) simulation: OnceLock<Box<crate::sim::SimulationPlan>>,",
         """pub(crate) simulation: OnceLock<Box<crate::sim::SimulationPlan>>,
    _end: phases::Switch<{ phases::RETIRE }>,"""),
        ("simulation: OnceLock::new(),",
         "simulation: OnceLock::new(), _begin: phases::Switch, _end: phases::Switch,"),
        ("let m = frame.source.parse()?;",
         """let top = self.stack.is_empty();
        if top { phases::enter(phases::TOP_FINISH); }
        let m = frame.source.parse()?;"""),
        ("let forward = connections::has_forward(&design);",
         """if top { phases::enter(phases::TOP_SCAN); }
        let forward = connections::has_forward(&design);"""),
        ("&frame.path, &mut self.cones)", "&frame.path, &mut self.cones, top)"),
        ("self.active.remove(&design.module);",
         "if top { phases::enter(phases::WALK); } self.active.remove(&design.module);"),
    ),
    "src/project/connections.rs": (
        ("summaries: &mut BTreeMap<String, Summary>,",
         "summaries: &mut BTreeMap<String, Summary>, top: bool,"),
        ("let summary = Graph::build(child, summaries).summary();",
         """if top {
                phases::enter(if build.reused.iter().any(|s| s == name) {
                    phases::CACHED_CONES
                } else {
                    phases::NEW_CONES
                });
            }
            let summary = Graph::build(child, summaries).summary();
            if top { phases::enter(phases::TOP_SCAN); }"""),
        ("let graph = Graph::build(d, summaries);",
         """if top { phases::enter(phases::TOP_GRAPH); }
    let graph = Graph::build(d, summaries);
    if top { phases::enter(phases::TOP_CYCLE); }"""),
    ),
    "src/sim.rs": (
        ("pub struct SimulationPlan {",
         "pub struct SimulationPlan {\n    _begin: phases::Switch<{ phases::DROP_PLAN }>,"),
        ("native: OnceLock<Result<orc::Compiled>>,",
         "native: OnceLock<Result<orc::Compiled>>,\n    _end: phases::Switch<{ phases::DROP_DEF }>,"),
        ("steps: OnceLock::new(),",
         "steps: OnceLock::new(), _begin: phases::Switch, _end: phases::Switch,"),
    ),
    "src/sim/hierarchy.rs": (
        ("let (forward, keys) = self.check_expansion(symbol)?;",
         """phases::enter(phases::LIMITS);
        let (forward, keys) = self.check_expansion(symbol)?;
        phases::enter(phases::LAYOUTS);"""),
        ("let mut stack = vec![Frame::new(top,", "phases::enter(phases::INLINE); let mut stack = vec![Frame::new(top,"),
        ("schedule(&mut model)?;", "phases::enter(phases::SCHEDULE); schedule(&mut model)?;"),
        ("let design = self.expand(symbol, inspect)?;",
         "let design = self.expand(symbol, inspect)?; phases::enter(phases::EXPAND);"),
    ),
}


def patch(root):
    patched = prepare(root)
    path = root / "src/phases.rs"
    clock = replace_once(path.read_text(), f"COUNT: usize = {len(ORIGINAL)};",
                         f"COUNT: usize = {len(PHASES)};")
    for i, name in enumerate(EXTRA, len(ORIGINAL)):
        clock += f"pub const {name.upper()}: usize = {i};\n"
    path.write_text(clock + DROP_CLOCK)
    for name, edits in EDITS.items():
        path = root / name
        text = path.read_text()
        for old, new in edits:
            text = replace_once(text, old, new)
        path.write_text(text + "\nuse crate::phases;\n")
    return {file: digest(root / file) for file in sorted(set(patched) | set(EDITS))}


def build(root):
    changes = patch(root)
    env = dict(os.environ, CARGO_TARGET_DIR=str(root / "target"),
               RUSTFLAGS=f"-C target-feature=+crt-static --remap-path-prefix={root}=.")
    env.pop("CARGO_ENCODED_RUSTFLAGS", None)
    subprocess.run(["cargo", "build", "--offline", "--release", "--locked", "--bin", "xdl",
                    "--target", TARGET, "-j4"], cwd=root, env=env, check=True)
    info = dict(commit=COMMIT, patched=changes, compiler=digest(binary(root)),
                rustc=subprocess.check_output(["rustc", "-Vv"], text=True))
    (root / "probe.json").write_bytes(encode(info))
    print(info["compiler"])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("out", type=Path)
    build(cli.parse_args().out.resolve())
