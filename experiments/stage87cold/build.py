"""Rebuild uninstrumented tests and diagnostics from the same RC2 tree."""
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
from ..stage87decode import STATIC
from ..stage87decode.build import DECIMAL, ORIGINAL, events
from . import HERE

PHASES = ("load", "model", "decode", "validate", "step", "compare", "encode",
          "collect", "frame", "raw", "serialize", "project", "expand", "flush")


def split_stages(root):
    """Extend the original counter probe, including explicit clock mode."""
    patch(root)
    vec = root / "src/vectors.rs"
    session = root / "src/session/v1.rs"
    driver = session.read_text()
    driver = replace_once(driver, "let plan = build.simulation_plan()?;",
                          "vectors::mark87(11); let plan = build.simulation_plan()?; "
                          "vectors::mark87(12);")
    driver = replace_once(driver, "Ok(success)", "vectors::mark87(10); Ok(success)")
    session.write_text(driver)
    text = events(vec.read_text())
    text = replace_once(text, "mark87(10);", "mark87(13);")
    text = replace_once(text, "[u64; 11]", f"[u64; {len(PHASES)}]")
    require(text.count("[0; 11]") == 2, "clock layout changed")
    vec.write_text(text.replace("[0; 11]", f"[0; {len(PHASES)}]"))


def build(out, changes=HERE):
    out.mkdir(parents=True)
    root = out / "tree"
    rev = COMMITS["test"]
    extract(root, rev, "Cargo.toml", "Cargo.lock", "build.rs", "src", "examples", "tests",
            "stdlib")
    vectors, session, project = [root / p for p in ("src/vectors.rs", "src/session/v1.rs",
                                                    "src/project.rs")]
    old, driver, default = [p.read_text() for p in (vectors, session, project)]
    decimal = replace_once(old, ORIGINAL, DECIMAL)
    info = dict(commit=rev, rustc=subprocess.check_output(["rustc", "-V"], text=True).strip(),
                patch=digest(changes / "reuse.patch"), builds={})

    def compile_one(label):
        flags = f"-C target-feature=+crt-static --remap-path-prefix={root}=."
        env = dict(os.environ, CARGO_TARGET_DIR=str(out / "target"), RUSTFLAGS=flags)
        env.pop("CARGO_ENCODED_RUSTFLAGS", None)
        subprocess.run(["cargo", "build", "--release", "--locked", "--offline", "--bin", "xdl",
                        "-j4", "--target", TARGET], cwd=root, env=env, check=True)
        exe = out / label
        shutil.copy2(out / "target" / TARGET / "release/xdl", exe)
        info["builds"][label] = dict(compiler=digest(exe), vectors=digest(vectors),
                                     session=digest(session), project=digest(project))
        (out / "builds.json").write_bytes(encode(info))

    compile_one("original")
    require(digest(out / "original") == STATIC, "static rebuild differs from RC2")
    subprocess.run(["git", "apply", str(changes / "reuse.patch")], cwd=root, check=True)
    reuse = project.read_text()
    require(default != reuse, "patch not applied")
    vectors.write_text(decimal)
    compile_one("fast")
    vectors.write_text(old)
    project.write_text(default)
    split_stages(root)
    compile_one("probe")
    vectors.write_text(replace_once(vectors.read_text(), ORIGINAL, DECIMAL))
    compile_one("decode_probe")
    project.write_text(reuse)
    compile_one("fast_probe")
    vectors.write_text(decimal)
    session.write_text(driver)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("out", type=Path)
    cli.add_argument("--bounded", action="store_true")
    args = cli.parse_args()
    build(args.out.resolve(), HERE / "bounded" if args.bounded else HERE)
