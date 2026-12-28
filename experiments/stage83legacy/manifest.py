"""Bind the two instrumented probes to their respective release source inputs."""
import argparse
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import subprocess
import tarfile

from ..stage72 import encode, require
from ..stage74 import digest
from ..stage74probe import MISSING, instrument, replace_once
from ..stage77.__main__ import package
from . import RC1, read


def build_identity(revision):
    cmd = ["git", "archive", revision, "src", "Cargo.toml", "Cargo.lock", "build.rs", "examples"]
    data = subprocess.check_output(cmd)
    with tarfile.open(fileobj=BytesIO(data)) as archive:
        files = {m.name: archive.extractfile(m).read() for m in archive.getmembers()
                 if m.isfile() and (m.name.endswith(".rs") or m.name in ("Cargo.lock", "Cargo.toml"))}
    project = instrument(files["src/project.rs"].decode())
    example = replace_once(files["examples/stage74.rs"].decode(), MISSING, "Ok(xdl::project::phases74())")
    return dict(original={k: sha256(v).hexdigest() for k, v in files.items()},
                project=sha256(project.encode()).hexdigest(), probe=sha256(example.encode()).hexdigest())


def verify(identity, candidate):
    packages = dict(base=read(RC1)["package"], test=candidate)
    require(candidate["version"] == "1.0.0-rc.2" and candidate["channel"] == "release-candidate"
            and identity["packages"] == packages, "wrong release")
    probes = identity["probes"]
    require(probes.keys() == packages.keys()
            and probes["base"]["binary"] != probes["test"]["binary"], "wrong probe pair")
    tools = {}
    for tag, pack in packages.items():
        binary = probes[tag]["binary"]
        require(probes[tag] == dict(build_identity(pack["commit"]), binary=binary), "changed probe source")
        tools[tag] = dict(compiler=pack["compiler"], probe=binary, version="xdl "+pack["version"])
    return tools


def manifest(work, base, test, revision):
    packages = dict(base=package(base), test=package(test))
    require(packages["test"]["commit"] == revision, "unexpected source revision")
    probes = {tag: read(work/tag/"probe.json") for tag in packages}
    for tag, row in probes.items():
        require(digest(work/tag/"release/examples/stage74") == row["binary"], "probe binary changed")
    result = dict(packages=packages, probes=probes)
    verify(result, packages["test"])
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("work", "rc1", "candidate"):
        parser.add_argument(key, type=Path)
    parser.add_argument("revision")
    args = parser.parse_args()
    print(encode(manifest(args.work, args.rc1, args.candidate, args.revision)).decode(), end="")
