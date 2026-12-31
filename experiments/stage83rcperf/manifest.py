"""Build and identify the two library probes before reserving the machine."""
import argparse
import hashlib
from io import BytesIO
import json
from pathlib import Path
import re
import subprocess
import tarfile

from .. import evidence
from ..stage74 import digest
from ..stage74.report import require
from ..stage77.__main__ import package
from ..stage79d import collect as replay
from ..stage82cpu.report import collect
from ..stage82delivery import read
from ..stage82events.__main__ import identity
from ..stage82events.build import snapshot
from . import ARCHIVE, historical

RC = historical("stage77/rc1/unified.json")


def reference():
    first = historical("stage79a/1.json.gz")
    return {key: first[key] for key in ("cases", "binaries")}


def check_history():
    original = reference()
    require([RC[k]["compiler"] for k in ("baseline", "package")] == original["binaries"],
            "incorrect historical reference")
    files = ("stage77/rc1/unified.json", "stage79c/samples.json.gz", "stage79c/edge/results.json.gz")
    paths = [Path("experiments") / name for name in (*files, "stage79d", "stage82cpu/shared")]
    with evidence.snapshot(ARCHIVE, *paths) as tree:
        root = tree/"experiments"
        events, delivery = root/"stage79d", root/"stage82cpu/shared"
        require(replay(events) == read(events/"summary.json")
                and collect(delivery, expected=original) == read(delivery/"summary.json"),
                "historical replay failed")
        controls = (*files, "stage79d/summary.json", "stage82cpu/shared/summary.json")
        return {key: digest(root/key) for key in controls}


def sources(commit):
    raw = subprocess.check_output(["git", "archive", commit, "build.rs", "Cargo.toml",
                                   "Cargo.lock", "src", "examples"])
    with tarfile.open(fileobj=BytesIO(raw)) as archive:
        result = {m.name: hashlib.sha256(archive.extractfile(m).read()).hexdigest()
                  for m in archive.getmembers() if m.isfile()
                  and (m.name.endswith(".rs") or m.name in ("Cargo.lock", "Cargo.toml"))}
    probe = evidence.read_bytes(ARCHIVE, "experiments/stage82events/stage82.rs")
    result["examples/stage82.rs"] = hashlib.sha256(probe).hexdigest()
    return result


def verify(manifest, revision):
    packs, builds = manifest["packages"], manifest["probes"]
    require(set(packs) == {"preview", "A", "B", "replica"} and set(builds) == {"A", "B"},
            "missing worktree")
    require(packs["preview"] == RC["baseline"] and packs["A"] == RC["package"], "wrong preview or RC1")
    b = packs["B"]
    require(packs["replica"] == b and b["version"] == "1.0.0-rc.2" and b["channel"] == "release-candidate"
            and b["commit"] == revision and re.fullmatch("[0-9a-f]{64}", revision), "wrong candidate")
    require(manifest["history"] == check_history(), "wrong history")
    for key in ("commit", "compiler", "sha256", "trial"):
        require(len({packs[k][key] for k in ("preview", "A", "B")}) == 3, f"duplicate {key}")
    require(builds["A"]["binary"] != builds["B"]["binary"]
            and builds["A"]["toolchain"] == builds["B"]["toolchain"], "incorrect probe builds")
    for k, build in builds.items():
        require(build["rev"] == packs[k]["commit"] and build["sources"] == sources(build["rev"]),
                "wrong source or probe")
        require(build["args"] == ["cargo", "build", "--release", "--locked", "--example", "stage82", "-j", "4"]
                and build["flags"] == dict(RUSTFLAGS=None, CARGO_ENCODED_RUSTFLAGS=None), "changed build")
    return dict(cases=reference()["cases"], binaries=[packs[k]["compiler"] for k in "AB"])


def identify(paths, probes, revision):
    identities = {k: identity(probes/k) for k in "AB"}
    manifest = dict(packages={k: package(p) for k, p in paths.items()},
                    history=check_history(), probes={k: v[1] for k, v in identities.items()})
    verify(manifest, revision)
    bins = {k: (paths[k]/"dist/kit/xdl").resolve(strict=True) for k in "AB"}
    kernels = {k: v[0] for k, v in identities.items()}
    bins["R"], kernels["R"] = bins["A"], kernels["A"]
    return manifest, bins, kernels


def options():
    cli = argparse.ArgumentParser(description=__doc__)
    for arg in ("preview", "rc1", "candidate", "replica", "probes"):
        cli.add_argument("--"+arg, type=Path, required=True)
    cli.add_argument("--revision", required=True)
    return cli


def directories(args):
    paths = dict(preview=args.preview, A=args.rc1, B=args.candidate, replica=args.replica)
    require(len({p.resolve(strict=True) for p in paths.values()}) == 4, "distinct package worktrees required")
    return paths


if __name__ == "__main__":
    args = options().parse_args()
    paths = directories(args)
    require(package(paths["B"])["commit"] == args.revision, "candidate revision")
    snapshot(RC["package"]["commit"], args.probes/"A")
    snapshot(args.revision, args.probes/"B")
    data, _, _ = identify(paths, args.probes, args.revision)
    with (args.probes/"manifest.json").open("x") as target:
        target.write(json.dumps(data, indent=2, sort_keys=True)+"\n")
