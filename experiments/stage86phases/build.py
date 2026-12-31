"""Add boundaries to a new, tracked-source-only RC2 snapshot below target/."""
import argparse
import io
import os
from pathlib import Path
import subprocess
import tarfile

from xumi_tools.coverage import require
from xumi_tools.project import digest
from ..stage72 import TARGET, encode
from ..stage74probe import replace_once
from . import COMMIT, HERE, PHASES

MARKS = {
    "src/session/v1.rs": (
        ("let snapshot = Snapshot::load(", "read"),
        ("let selection = libraries::Selection::load(", "select"),
        ("Ok(Self {\n            selection,", "read"),
        ("if snapshot.sources.len() == 1 + req.libs.len()", "aliases"),
        ("let build = project.build_with_libraries(", "index"),
        ("let mut plan_reused = false;", "render"),
        ("let plan = build.simulation_plan()?;", "expand"),
        ("vectors::planned_to(plan, events, text, bytes)?;", "state"),
        ("result.map_err(|mut e: Error|", "reply"),
        ("let mut reply = diagnostic(&req, e);", "reply"),
    ),
    "src/project.rs": (
        ("walk.run(params)?;", "walk"),
        ("let mut result = walk.next;", "timing"),
        ("result.external = if let Some(previous)", "publish"),
    ),
    "src/sim.rs": (
        ("let compile = || Program::compile(design, explicit_clocks);", "program"),
        ("let mut bank = Bank::new(design, program.slots);", "state"),
    ),
    "src/vectors.rs": (
        ("for line in reader.lines() {", "decode"),
        ("let has_before = sim.step_into(&row.inputs.0,", "step"),
        ("row.report::<STRUCTURED>(", "compare"),
        ("encode(\n            line,\n            &SampleLine {", "encode"),
        ('stream.finish(count, checked, "interpreter", out)', "reply"),
    ),
}


def patch(root):
    clock = (HERE / "clock.rs").read_text()
    clock += f"\nconst COUNT: usize = {len(PHASES)};\n"
    for i, phase in enumerate(PHASES):
        clock += f"pub const {phase.upper()}: usize = {i};\n"
    (root / "src/phases.rs").write_text(clock)
    lib = root / "src/lib.rs"
    lib.write_text(lib.read_text() + "\npub mod phases;\n")
    manifest = root / "Cargo.toml"
    manifest.write_text(replace_once(manifest.read_text(), '["fs", "std"]', '["fs", "std", "time"]'))
    for file, marks in MARKS.items():
        path = root / file
        text = path.read_text()
        namespace = "crate" if file in ("src/project.rs", "src/sim.rs") else "xdl"
        for anchor, phase in marks:
            require(phase in PHASES, f"unknown phase {phase}")
            marker = f"{namespace}::phases::enter({namespace}::phases::{phase.upper()});"
            text = replace_once(text, anchor, f"{marker} {anchor}")
        if file == "src/session/v1.rs":
            for anchor, addition in (
                ("for line in io::stdin()", 'let report = std::env::var_os("XDL_PHASES86").is_some(); '
                                           'let ready = xdl::phases::now();'),
                ("let mut writer = Some(out);", "xdl::phases::start();"),
            ):
                text = replace_once(text, anchor, f"{addition} {anchor}")
            text = replace_once(text, "out.flush()?;", "out.flush()?; if report { xdl::phases::finish(ready); }")
        if file == "src/vectors.rs":
            end = "stream.record(count, &encoded, out)?;"
            text = replace_once(text, end, end + " xdl::phases::enter(xdl::phases::DECODE);")
        path.write_text(text)
    return {file: digest(root / file) for file in (*MARKS, "src/lib.rs", "src/phases.rs", "Cargo.toml")}


def prepare(root):
    target = (HERE.parents[1] / "target").resolve()
    require(root.resolve().is_relative_to(target) and root.resolve() != target,
            "choose a new probe directory below target/")
    root.mkdir(parents=True)
    source = subprocess.check_output(["git", "archive", COMMIT, "Cargo.toml", "Cargo.lock",
                                      "build.rs", "src", "examples/*.rs"])
    with tarfile.open(fileobj=io.BytesIO(source)) as tar:
        tar.extractall(root, filter="data")
    return patch(root)


def binary(root):
    return root / "target" / TARGET / "release/xdl"


def build(root):
    changes = prepare(root)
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
