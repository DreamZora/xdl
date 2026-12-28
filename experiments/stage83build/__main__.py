"""Verify two real installations built from a separately supplied Git commit."""
import argparse
from pathlib import Path
import subprocess

from ..stage18.source import contents, revision
from ..stage51.kit import verify
from ..stage72 import digest, encode, require
from ..stage77.__main__ import package
from . import MASK, NOTES, RC1, read, verify_evidence, verify_quick


def pair(first, second, old, commit, *, quick):
    require(package(old) == read(RC1 / "unified.json")["package"], "foreign baseline")
    for path in ("tree", "dist/kit/xdl", "dist/trial.tar.gz", "dist/xdl-linux-x86_64.tar.gz",
                 "jit/release/xdl", "default/release/xdl", "f45.json"):
        require(not (first/path).samefile(second/path), f"reused {path}")
    results = []
    for work, peer in ((first, second), (second, first)):
        repo = work / "tree"
        require(subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip() == commit
                and not subprocess.check_output(["git", "status", "--porcelain"], cwd=repo), "wrong checkout")
        meta = package(work)
        dist = work / "dist"
        manifest, _ = verify((dist / "trial.tar.gz").read_bytes(), commit, read(peer / "dist/receipt.json"))
        release = read(dist / "kit/release.json")
        cross = read(work / "f45.json")
        verify_evidence(commit, meta, release, cross, read(dist / "isolation.json"))
        require(cross["manifest"] == manifest, "stale F45 manifest")
        for name in (*NOTES, "START.md"):
            folder = "stage72" if name == "START.md" else "stage83build"
            require(contents(commit, f"experiments/{folder}/{name}") == (dist / "kit" / name).read_bytes(),
                    "wrong " + name)
        libs = {k: v for k, v in release["sha256"].items() if k.startswith("stdlib/")}
        results.append(dict(package=meta, programs=cross["binaries"], f45=digest((work / "f45.json").read_bytes()),
                            release=digest(encode(release)), lock=manifest["lock_sha256"], rustc=manifest["rustc"],
                            libraries=dict(files=len(libs), sha256=digest(encode(libs)), mask=libs[MASK])))
    require(results[0] == results[1], "builds differ")
    report = dict(baseline=package(old), builds=results)
    if quick:
        paths = {name: second / f"{name}-short/results.json" for name in ("mcu", "npu", "fpga")}
        verify_quick(meta, short=read(second / "mcu-short/short.json"),
                     **{k: read(path) for k, path in paths.items()})
        report["quick"] = {k: digest(path.read_bytes()) for k, path in paths.items()}
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("revision")
    for name in ("one", "two", "rc1"):
        cli.add_argument(name, type=Path)
    cli.add_argument("--quick", action="store_true", help="also require the second build's three short runs")
    args = cli.parse_args()
    report = pair(args.one, args.two, args.rc1, revision(args.revision), quick=args.quick)
    print(encode(report).decode(), end="")


if __name__ == "__main__":
    main()
