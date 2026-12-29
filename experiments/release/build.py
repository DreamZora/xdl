"""Cross-check two independently built 1.0 kits against an external revision and RC2."""
import argparse
from pathlib import Path
import subprocess

from ..stage18.source import contents, revision
from ..stage51.kit import verify
from ..stage72 import digest, encode, require
from ..stage77.__main__ import package
from ..stage83build import read

HERE = Path(__file__).resolve().parent
RC = HERE.parent / "stage83build/rc2"
CHANGED = {"xdl", "manifest.json", "README.md", "CHANGES.md", "SUPPORT.md", "LIBRARIES.md"}


def check(work, peer, commit):
    root, dist = work / "tree", work / "dist"
    require(subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip() == commit
            and not subprocess.check_output(["git", "status", "--porcelain"], cwd=root), "checkout")
    for path in ("tree", "default/release/xdl", "jit/release/xdl", "dist/kit/xdl",
                 "dist/trial.tar.gz", "dist/xdl-linux-x86_64.tar.gz", "f45.json"):
        require(not (work / path).samefile(peer / path), f"shared {path}")
    meta = package(work)
    require(meta["version"] == "1.0.0" and meta["channel"] == "stable" and
            meta["commit"] == commit, "wrong release")
    manifest, _ = verify((dist / "trial.tar.gz").read_bytes(), commit, read(peer / "dist/receipt.json"))
    cross = read(work / "f45.json")
    reference = read(RC / "f45.json")
    require(cross == dict(reference, commit=commit, manifest=manifest, kit=meta["trial"],
                          binaries=cross["binaries"]) and
            manifest["features"] == reference["manifest"]["features"], "changed cross-build behavior")
    kit = dist / "kit"
    files = read(kit / "release.json")["sha256"]
    prior = read(RC / "release.json")["sha256"]
    require(files.keys() == prior.keys() | {"RIGHTS.md"} and
            {k for k in prior if prior[k] != files[k]} == CHANGED, "unexpected content changes")
    for path in ("RIGHTS.md", "experiments/stage72/START.md", "experiments/release/SUPPORT.md",
                 "experiments/release/LIBRARIES.md", "experiments/release/CHANGES.md"):
        require(digest(contents(commit, path)) == files[Path(path).name], path)
    require(not any(prefix in (kit / "xdl").read_bytes() for prefix in
                    (b"/home/", str(root).encode(), b"/.cargo/registry/")), "embedded host path")
    expected = read(RC / "isolation.json")
    expected["transcript"][0]["output"] = digest(b"xdl 1.0.0\n")
    require(read(dist / "isolation.json") == expected and digest(encode(expected)) == meta["isolation"]
            and meta["commands"] == 35 and meta["rejected"] == 8, "isolated exercises")
    return dict(package=meta, programs=cross["binaries"], f45=digest((work / "f45.json").read_bytes()),
                release=digest((kit / "release.json").read_bytes()), lock=manifest["lock_sha256"],
                features=manifest["features"], rustc=manifest["rustc"])


def pair(root, commit):
    a, b = root / "one", root / "two"
    result = check(a, b, commit)
    require(result == check(b, a, commit), "mismatched independent builds")
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("revision")
    args = cli.parse_args()
    print(encode(pair(args.root.resolve(), revision(args.revision))).decode(), end="")
