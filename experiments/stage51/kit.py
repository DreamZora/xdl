"""Check a trusted local trial package against a separately selected Git commit."""
import io
import json
import os
from pathlib import Path
import subprocess
import tarfile
from tempfile import TemporaryDirectory

from ..stage18.__main__ import build, digest, require
from ..stage18.source import cargo, contents


def inventory(commit, features):
    # Independent inventory of the public trial format. Never use manifest
    # membership or the current worktree as the definition of a complete kit.
    examples = ["examples/imports", "examples/std"]
    libraries = ["stdlib/trial", "stdlib/std"]
    if "native" in features:
        examples.append("examples/native")
        libraries.append("stdlib/native")
    fixed = ["examples/blink/next.xdl", "examples/blink/short.jsonl",
             "examples/word_view/ProductView.xdl", "examples/word_view/short.jsonl",
             "stdlib/examples/LimitStage.xdl", "stdlib/examples/short.jsonl", "stdlib/trial.xdl"]
    doc = "experiments/stage18/QUICKSTART.md"
    tree = subprocess.check_output(["git", "archive", commit, doc, *fixed, *examples, *libraries])
    files = {}
    with tarfile.open(fileobj=io.BytesIO(tree)) as tar:
        for member in tar:
            if not member.isfile():
                continue
            path = Path(member.name)
            folder = str(path.parent)
            if (member.name in [doc, *fixed] or
                    (folder in libraries and path.suffix == ".xdl") or
                    (folder in examples and path.suffix in (".xdl", ".jsonl")) or
                    (member.name.startswith("examples/imports/") and path.suffix == ".xdl")):
                name = "README.md" if member.name == doc else member.name
                files[name] = digest(tar.extractfile(member).read())
    return files


def unique(items):
    obj = dict(items)
    require(len(obj) == len(items), "duplicate JSON key")
    return obj


def verify(data, commit, receipt=None):
    config = cargo(commit)
    fields = dict(commit=commit, version=config["package"]["version"],
                  features=config["features"]["default"], channel="local-trial",
                  target="x86_64-unknown-linux-gnu", lock_sha256=digest(contents(commit, "Cargo.lock")))
    expected = inventory(commit, fields["features"])
    names = expected.keys() | {"manifest.json", "xdl"}
    files = {}
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        for item in archive:
            name = item.name
            require(name in names and name not in files, f"unexpected or duplicate member {name}")
            require(item.isfile() and item.mode == (0o755 if name == "xdl" else 0o644),
                    f"invalid member {name}")
            files[name] = archive.extractfile(item).read()
    require(files.keys() == names, f"missing members {sorted(names - files.keys())}")
    meta = json.loads(files["manifest.json"], object_pairs_hook=unique)
    require(isinstance(meta, dict) and meta.keys() == fields.keys() | {"rustc", "sha256"}, "manifest keys")
    for key, value in fields.items():
        require(meta[key] == value, f"kit {key}")
    require(isinstance(meta["rustc"], str) and meta["rustc"].startswith("rustc "), "kit rustc")
    hashes = meta["sha256"]
    require(isinstance(hashes, dict) and hashes.keys() == names - {"manifest.json"}, "manifest inventory")
    for path, claimed in hashes.items():
        require(digest(files[path]) == claimed, f"wrong checksum {path}")
    for path, checksum in expected.items():
        require(hashes[path] == checksum, f"wrong source {path}")
    # An archive cannot attest to the identity of its own executable.
    # The fallback costs one static build but keeps old CLI calls functional.
    if receipt is None:
        with TemporaryDirectory() as work:
            require(digest(build(Path(work), commit)) == digest(data), "independent rebuild")
    else:
        require(isinstance(receipt, dict) and receipt.get("commit") == commit, "receipt commit")
        require(receipt.get("compiler") == hashes["xdl"], "receipt executable")
        require(receipt.get("sha256") == digest(data), "receipt archive")
    return meta, files


def unpack(root, data, commit, receipt):
    meta, files = verify(data, commit, receipt)
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    binary = root / "xdl"
    binary.chmod(0o755)
    return meta


def check_linkage(binaries):
    for role, binary in binaries.items():
        elf = subprocess.check_output(["readelf", "-d", "-l", binary], env=dict(os.environ, LC_ALL="C"))
        if role == "static":
            require(b"NEEDED" not in elf and b"INTERP" not in elf, "dynamic dependencies")
        else:
            require(b"NEEDED" in elf and b"INTERP" in elf, f"expected dynamic {role}")
