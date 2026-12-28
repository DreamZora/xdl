"""Build a one-factor decimal conversion trial and local probes from frozen RC2."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess

from ..stage72 import TARGET, encode, require
from ..stage74probe import digest, replace_once
from ..stage87counter import COMMITS
from ..stage87counter.build import patch
from ..stage87counter.cross_build import extract
from . import STATIC

ORIGINAL = "T::from(raw.parse::<BigUint>().map_err(de::Error::custom)?)"
# RawValue and the existing all-ASCII-digit guard still run before this expression.
DECIMAL = """if raw.len() <= 19 {
                            T::from(BigUint::from(raw.parse::<u64>().map_err(de::Error::custom)?))
                        } else {
                            T::from(raw.parse::<BigUint>().map_err(de::Error::custom)?)
                        }"""


def events(text):
    # Keep the 87a intervals and include initial plan creation in the model interval.
    start = 'replay::<STRUCTURED, _>(design, reader, out, "event", |index, row: Event, line| {'
    text = replace_once(text, start, start + " mark87(2);")
    for anchor, phase in (
            ("let stream = Stream::<STRUCTURED> { design, kind };", 1),
            ("let after = sim.event_slots(inputs)?;", 3),
            ("if let Some(Pins(expected)) = &row.expect {\n            outputs.compare::<STRUCTURED", 4),
            ("encode(\n            line,\n            &EventLine {", 5),
            ("Ok(row.expect.is_some())\n    })\n}\n\n#[cfg(test)]", 6)):
        text = replace_once(text, anchor, f"mark87({phase}); {anchor}")
    return text


def jit_probe(text):
    # Timings are the original plan's values, even on a cache hit.
    anchor = "let mut sim = plan.orc()?;"
    return replace_once(text, anchor, anchor + """
    let t = sim.timings();
    eprintln!("{:?}", [t.lower_ns, t.parse_ns, t.optimize_ns, t.compile_ns]);""")


def build(out):
    out.mkdir(parents=True)
    root = out / "tree"
    rev = COMMITS["test"]
    extract(root, rev, "Cargo.toml", "Cargo.lock", "build.rs", "src", "examples/*.rs")
    vectors = root / "src/vectors.rs"
    session = root / "src/session/v1.rs"
    jit = root / "src/vectors/jit.rs"
    old, driver = vectors.read_text(), session.read_text()
    info = dict(commit=rev, rustc=subprocess.check_output(["rustc", "-V"], text=True).strip(),
                llvm=subprocess.check_output(["llvm-config-21", "--version"], text=True).strip(),
                builds={})

    def compile_one(label, orc=False):
        flags = f"--remap-path-prefix={root}=."
        env = dict(os.environ, CARGO_TARGET_DIR=str(out / "target"),
                   RUSTFLAGS=flags if orc else f"-C target-feature=+crt-static {flags}")
        env.pop("CARGO_ENCODED_RUSTFLAGS", None)
        args = ["--features", "llvm-orc"] if orc else ["--target", TARGET]
        subprocess.run(["cargo", "build", "--release", "--locked", "--offline", "--bin", "xdl",
                        "-j4", *args], cwd=root, env=env, check=True)
        exe = out / label
        shutil.copy2(out / "target" / ("" if orc else TARGET) / "release/xdl", exe)
        info["builds"][label] = dict(compiler=digest(exe), vectors=digest(vectors),
                                     session=digest(session), jit=digest(jit))
        (out / "builds.json").write_bytes(encode(info))

    compile_one("original")
    require(digest(out / "original") == STATIC, "static rebuild differs from RC2")
    vectors.write_text(replace_once(old, ORIGINAL, DECIMAL))
    compile_one("fast")
    vectors.write_text(old)
    patch(root)
    probe = events(vectors.read_text())
    vectors.write_text(probe)
    compile_one("probe")
    vectors.write_text(replace_once(probe, ORIGINAL, DECIMAL))
    compile_one("fast_probe")
    vectors.write_text(old)
    session.write_text(driver)
    jit.write_text(jit_probe(jit.read_text()))
    compile_one("jit_probe", orc=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("out", type=Path)
    build(cli.parse_args().out.resolve())
