"""Build two static V1 probes from frozen Git trees, excluding the working tree."""
import argparse
import io
import os
from pathlib import Path
import subprocess
import tarfile

from ..stage72 import TARGET, encode
from ..stage74probe import digest, replace_once
from . import COMMITS, HERE


def patch(root):
    session = root / "src/session/v1.rs"
    vectors = root / "src/vectors.rs"
    s = session.read_text()
    for anchor, marker in (
            ("let mut writer = Some(out);", "start87()"),
            ("if snapshot.sources.len() == 1 + req.libs.len()", "mark87(0)"),
            ("vectors::planned_to(plan, events, text, bytes)?;", "mark87(1)"),
            ("RawValue::from_string(String::from_utf8(bytes)", "mark87(8)"),
            ('serde_json::to_writer(writer.expect("buffered response"),', "mark87(9)")):
        s = replace_once(s, anchor, f"vectors::{marker}; {anchor}")
    session.write_text(replace_once(s, "out.flush()?;", "out.flush()?; vectors::finish87();"))
    v = vectors.read_text()
    for anchor, i in (
            ("row.validate(design, index, |v| sim.validate(v, true))?;", 2),
            ("let has_before = sim.step_into(&row.inputs.0,", 3),
            ("row.report::<STRUCTURED>(", 4),
            ("encode(\n            line,\n            &SampleLine {", 5),
            ("Ok(self.expect.is_some())", 6)):
        v = replace_once(v, anchor, f"mark87({i}); {anchor}")
    end = "stream.record(count, &encoded, out)?;"
    v = replace_once(v, end, end + " mark87(7);")
    vectors.write_text(v + (HERE / "clock.rs").read_text())
    return {"vectors": digest(vectors), "session": digest(session)}


def binary(out, label):
    return out / label / "target" / TARGET / "release/xdl"


def build(out):
    out.mkdir(parents=True)
    info = {"rustc": subprocess.check_output(["rustc", "-Vv"], text=True)}
    for label, commit in COMMITS.items():
        root = out / label
        source = subprocess.check_output(["git", "archive", commit, "Cargo.toml", "Cargo.lock",
                                          "build.rs", "src", "examples/*.rs"])
        with tarfile.open(fileobj=io.BytesIO(source)) as tar:
            tar.extractall(root, filter="data")
        changes = patch(root)
        env = dict(os.environ, CARGO_TARGET_DIR=str(root / "target"),
                   RUSTFLAGS=f"-C target-feature=+crt-static --remap-path-prefix={root}=.")
        env.pop("CARGO_ENCODED_RUSTFLAGS", None)
        subprocess.run(["cargo", "build", "--offline", "--release", "--locked", "--bin", "xdl",
                        "--target", TARGET, "-j4"], cwd=root, env=env, check=True)
        info[label] = dict(commit=commit, patched=changes, compiler=digest(binary(out, label)))
    (out / "probes.json").write_bytes(encode(info))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("out", type=Path)
    build(cli.parse_args().out.resolve())
