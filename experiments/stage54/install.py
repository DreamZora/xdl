"""Exercise a bare compiler, then a relocated set of optional tools and packages."""
import argparse
import json
from pathlib import Path
from shutil import copy2, copytree, ignore_patterns
import subprocess
import sys
from tempfile import TemporaryDirectory

from experiments.legacy_release import ROOT as V1

ROOT = Path(__file__).resolve().parents[2]


def check(root, compiler):
    def run(*args, error=None):
        result = subprocess.run(args, cwd=root, capture_output=True, text=True, timeout=60)
        if error is None and result.returncode == 0:
            return result.stdout
        if error and result.returncode != 0 and error in result.stderr:
            return
        raise RuntimeError((args, result.returncode, result.stdout[:500], result.stderr[:500]))

    # No Python tool, project manifest or package installed.
    exe = copy2(compiler, root / "xdl")
    for ext in ("xdl", "jsonl"):
        copy2(V1 / "examples/std" / f"MaskedPick.{ext}", root)
    copytree(V1 / "stdlib", root / "source libraries")
    pick = (exe, "MaskedPick.xdl")
    run(*pick, "--emit", "v", error="E_IMPORT")
    for option in (("--sim", "MaskedPick.jsonl"), ("--emit", "v"), ("--emit", "sv"),
                   ("--emit", "rtlil"), ("--emit", "gates")):
        actual = run(*pick, "--library-root", "source libraries", *option)
        expected = run(*pick, "--library", "std.bits=source libraries/std/bits.xdl", *option)
        if not actual or actual != expected:
            raise ValueError(f"directory and index disagree on {option}")
    print("bare xdl: explicit root, exact binding, four outputs and replay match")

    # No legacy command shims, package discovery, user site or PYTHONPATH.
    copytree(ROOT / "xdl_tools", root / "xdl_tools",
             ignore=ignore_patterns("__pycache__", "iceio", "iceproduct", "legacy.py"))
    copy2(ROOT / "examples/stage54bind/Bank.xdl", root)
    copytree(ROOT / "examples/stage54bind/local", root / "my cells")
    copytree(ROOT / "extensions/ice40/register", root / "external")
    tools = (sys.executable, "-E", "-S", "-m", "xdl_tools")
    packages = ("--extension", "my cells", "--extension", "external")
    project = (*tools, "project", "xdl.toml", "--compiler", exe, "--emit", "v")
    manifest = root / "xdl.toml"
    common = 'version=1\ntop="Bank"\nsource="Bank.xdl"\n'
    manifest.write_text(common)
    first = run(*project, *packages, "--write-lock")
    manifest.write_text(common + 'extensions=["external","my cells"]\n')
    if not first or first != run(*project, "--locked"):
        raise ValueError("relocated package selection differs")
    lock = run(*tools, "extensions", *packages, "--write-lock", "packages.json")
    if set(json.loads(lock)["roots"]) != {"ice40.register", "local.cells"}:
        raise ValueError("missing package in closure")
    run(*tools, "bind", "Bank.xdl", "--compiler", exe, *packages,
        "--device", "lab", "--out", "mapped", "--verify")
    model = root / "my cells/LabReg.v"
    data = model.read_bytes()
    model.write_bytes(data + b"\n")
    run(*project, "--locked", error="E_LOCK")
    run(*tools, "extensions", *packages, "--locked", "packages.json", error="E_EXTENSION")
    model.write_bytes(data)
    if (run(*project, "--locked") != first or
            run(*tools, "extensions", *packages, "--locked", "packages.json") != lock):
        raise ValueError("failed to restore original packages")
    print("optional tools: two packages, lock reuse, binding, tamper and recovery match")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    args = cli.parse_args()
    with TemporaryDirectory(prefix="xdl 54 ") as tmp:
        check(Path(tmp), args.compiler.resolve(strict=True))
