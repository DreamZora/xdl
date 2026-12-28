"""Isolated uninstrumented release builds of a common measurement example."""
import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
from time import monotonic_ns

from ..stage74 import digest
from ..stage74.report import require
from . import BASE, HERE


def snapshot(rev, out):
    require(platform.system() == "Linux" and platform.machine() == "x86_64", "Linux x86-64 only")
    full = subprocess.check_output(["git", "rev-parse", "--verify", rev+"^{commit}"], text=True).strip()
    out = out.resolve()
    work = out/"snapshot"
    out.mkdir(parents=True)
    work.mkdir()
    data = subprocess.check_output(["git", "archive", full, "build.rs", "Cargo.toml",
                                    "Cargo.lock", "src", "examples"])
    subprocess.run(["tar", "xf", "-"], cwd=work, input=data, check=True)
    shutil.copyfile(HERE/"stage82.rs", work/"examples/stage82.rs")
    manifest = {str(p.relative_to(work)): digest(p) for p in work.rglob("*") if p.is_file()
                and (p.suffix == ".rs" or p.name in ("Cargo.lock", "Cargo.toml"))}
    toolchain = {tool: subprocess.check_output([tool, "--version", "--verbose"], text=True)
                 for tool in ["cargo", "rustc"]}
    flags = {k: os.environ.get(k) for k in ("RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS")}
    args = ["cargo", "build", "--release", "--locked", "--example", "stage82", "-j", "4"]
    start = monotonic_ns()
    subprocess.run([*args, "--target-dir", out], cwd=work, check=True)
    elapsed = monotonic_ns()-start
    binary = out/"release/examples/stage82"
    info = dict(rev=full, flags=flags, args=args, toolchain=toolchain, sources=manifest,
                build_ns=elapsed, binary=digest(binary), bytes=binary.stat().st_size)
    (out/"manifest.json").write_text(json.dumps(info, indent=2, sort_keys=True)+"\n")
    print(full, info["binary"], elapsed/1e9)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--rev", default=BASE)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    snapshot(args.rev, args.out)
