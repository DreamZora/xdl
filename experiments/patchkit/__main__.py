"""Build a static kit from Git and exercise two clean installations, or verify an existing download."""

import argparse
from contextlib import chdir
import io
import os
from pathlib import Path
import subprocess
import tarfile
from tempfile import TemporaryDirectory

from ..stage18.__main__ import static_environment
from ..stage72 import TARGET, dependencies, digest, encode, install, require
from . import PACKAGE, VERSION, compose, inputs, verify
from .isolate import audit


def build(rev, out):
    sources, lock = inputs(rev)
    out.mkdir(parents=True)
    with TemporaryDirectory() as temp:
        root = Path(temp)
        src = subprocess.check_output(["git", "archive", rev, "--", "Cargo.toml", "Cargo.lock",
                                       "build.rs", "src", "examples/*.rs"])
        with tarfile.open(fileobj=io.BytesIO(src)) as tar:
            tar.extractall(root, filter="data")
        env = dict(static_environment(root, VERSION), CARGO_TARGET_DIR=str(root / "target"))
        with chdir(root):
            deps = dependencies()
            subprocess.run(["cargo", "build", "--locked", "--offline", "--release", "--bin", "xdl",
                            "--target", TARGET, "-j4"], check=True, env=env)
            binary = root / "target" / TARGET / "release/xdl"
            elf = subprocess.check_output(["readelf", "-h", "-d", "-l", binary], env=dict(os.environ, LC_ALL="C"))
            require(b"NEEDED" not in elf and b"INTERP" not in elf, "not a standalone executable")
            require(b"DYN (Position-Independent Executable file)" in elf and b"(RELR)" in elf
                    and b"PIE" in elf, "expected static PIE with packed relative relocations")
            compiler = binary.read_bytes()
            rustc = subprocess.check_output(["rustc", "-V"], text=True).strip()
    blob = compose(rev, sources, lock, compiler, deps, rustc)
    files = verify(blob, digest(blob), rev)
    kit = out / "kit"
    install(files, kit)
    run = audit(kit)
    require({k: (kit / k).read_bytes() for k in files} == files, "installed contents changed")
    result = dict(commit=rev, channel="stable", version=VERSION,
                  sha256=digest(blob), compiler=digest(compiler), files=len(files),
                  commands=run["per_install"], rejected=run["intentional_errors"],
                  isolation=digest(encode(run)))
    (out / "isolation.json").write_bytes(encode(run))
    (out / "report.json").write_bytes(encode(result))
    (out / PACKAGE).write_bytes(blob)
    (out / "SHA256SUMS").write_text(f"{digest(blob)}  {PACKAGE}\n")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out", type=Path, help="new output directory")
    mode.add_argument("--verify", type=Path, help="existing downloaded kit")
    parser.add_argument("--revision", required=True, help="full trusted commit hash")
    parser.add_argument("--sha256", help="external SHA-256 for --verify")
    args = parser.parse_args()
    if bool(args.verify) != bool(args.sha256):
        parser.error("supply --verify and --sha256 together")
    if args.verify:
        files = verify(args.verify.read_bytes(), args.sha256, args.revision)
        print("verified", args.revision, digest(files["xdl"]))
    else:
        print(encode(build(args.revision, args.out.resolve())).decode(), end="")


if __name__ == "__main__":
    main()
