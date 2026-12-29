"""Private 1.0.1 kit. Authenticate against an external digest and pinned Git inputs."""

import io
import json
import subprocess
import tarfile
import tomllib

from ..stage18.source import revision
from ..stage72 import TARGET, archive, digest, encode, read_members, require

VERSION = "1.0.1"
# The locked target dependencies still match the independently archived RC2
# inventory. Cargo.lock also has four Windows-only entries outside this target.
TARGET_DEPS = "b349870f5288be9ed7a08f35fb3d0cab092222ab57b3ec38dcde5ff00c09203b"
PACKAGE = f"xdl-{VERSION}-linux-x86_64.tar.gz"
LIBRARIES = {f"stdlib/std/{name}.xdl" for name in ("flow", "numeric", "XStored", "XExtend", "XNarrow")}
EXAMPLES = {
    "examples/blink/next.xdl", "examples/blink/short.jsonl",
    "examples/native/BlockFold.xdl", "examples/native/short.jsonl",
    "examples/stage61/EventMeter.xdl", "examples/stage61/Toggle.xdl", "examples/stage63/budgets.xdlt",
    "examples/stage54bind/Bank.xdl", "examples/stage54bind/short.jsonl",
    *(f"examples/stage54bind/local/{name}" for name in (
        "Gate.xdl", "LabGate.v", "LabReg.v", "Lane.xdl", "Logic.xdl",
        "Multiply.xdl", "SampleReg.xdl", "package.toml")),
}
LOCAL = {
    "README.md", "START.md", "CHANGES.md", "SUPPORT.md", "LIBRARIES.md",
    "examples/std/LimitStage.xdl", "examples/std/short.jsonl",
    "examples/user/Use.xdl", "examples/user/short.jsonl",
    "examples/user/libs/demo/logic.xdl", "examples/user/libs/demo/Probe.xdl",
}
# Explicit paths prevent an extra example or private helper from silently entering the archive.
SOURCES = {**{k: k for k in LIBRARIES | EXAMPLES | {"RIGHTS.md"}},
           **{k: "experiments/patchkit/" + k for k in LOCAL}}
FEATURES = ["local-types", "word-ops", "full-product", "native", "reset-budgets"]


def inputs(rev):
    require(revision(rev) == rev, "expected the full commit")
    tracked = subprocess.check_output(["git", "ls-tree", "-r", "--name-only", rev, "--", "stdlib"],
                                      text=True).splitlines()
    require({k for k in tracked if k.endswith(".xdl")} == LIBRARIES, "unexpected source library")
    raw = subprocess.check_output(["git", "archive", rev, "--", "Cargo.toml", "Cargo.lock", *SOURCES.values()])
    with tarfile.open(fileobj=io.BytesIO(raw)) as tar:
        def read(path):
            entry = tar.getmember(path)
            require(entry.isfile() and entry.size, path)
            return tar.extractfile(entry).read()

        cargo = tomllib.loads(read("Cargo.toml").decode())
        require(cargo["package"]["version"] == VERSION and not cargo["package"]["publish"]
                and cargo["features"]["default"] == FEATURES, "version, publishing or features")
        return {k: read(v) for k, v in SOURCES.items()}, read("Cargo.lock")


def compose(rev, sources, lock, compiler, deps, rustc):
    require(sources.keys() == SOURCES.keys(), "unexpected package source")
    files = dict(sources, xdl=compiler)
    files["dependencies.json"] = encode(deps)
    release = dict(schema=1, commit=rev, target=TARGET, version=VERSION, channel="stable",
                   rustc=rustc, features=FEATURES, lock_sha256=digest(lock),
                   sha256={k: digest(v) for k, v in files.items()})
    return archive({**files, "release.json": encode(release)})


def verify(blob, expected, rev):
    """Never run downloaded code. Use the trusted receipt and the matching Git history."""
    require(digest(blob) == expected, "external release digest")
    files = read_members(blob)
    require(files.keys() == SOURCES.keys() | {"xdl", "dependencies.json", "release.json"},
            "unexpected archive membership")
    sources, lock = inputs(rev)
    require(all(files[k] == data for k, data in sources.items()), "archive differs from pinned inputs")
    release = json.loads(files["release.json"])
    require(release["rustc"].startswith("rustc ") and files["xdl"].startswith(b"\x7fELF"), "compiler")
    require(digest(files["dependencies.json"]) == TARGET_DEPS, "changed target inventory")
    deps = json.loads(files["dependencies.json"])
    locked = {p["name"] + "@" + p["version"]: p for p in tomllib.loads(lock.decode())["package"]
              if p.get("source")}
    require(deps and deps.keys() <= locked.keys() and all(
        row["checksum"] == locked[k]["checksum"] and row["source"] == locked[k]["source"] and row["license"]
        for k, row in deps.items()), "unlocked dependency")
    require(compose(rev, sources, lock, files["xdl"], deps, release["rustc"]) == blob,
            "release identity, contents or archive layout")
    return files
