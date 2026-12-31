"""Local, deterministic engineering kit. Never use a kit's own digest as approval."""
import io
import json
from pathlib import Path, PurePosixPath
import subprocess
import tarfile
import tomllib

from ..stage18.__main__ import TARGET, archive, digest, require

CHANNEL = {"0.6.0": "engineering-preview", "1.0.0-rc.1": "release-candidate",
           "1.0.0-rc.2": "release-candidate", "1.0.0": "stable"}
EXTRA = ["examples/stage54bind", "examples/stage61", "examples/stage63/budgets.xdlt"]


def encode(obj):
    return (json.dumps(obj, sort_keys=True, indent=2) + "\n").encode()


def read_members(blob):
    files = {}
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as stream:
        for entry in stream:
            name = entry.name
            path = PurePosixPath(name)
            require(entry.isfile() and not path.is_absolute() and ".." not in path.parts
                    and name and path.as_posix() == name and name not in files, name)
            require(entry.mode == (0o755 if name in ("xdl", "xumi") else 0o644), name)
            files[name] = stream.extractfile(entry).read()
    return files


def dependencies():
    # Inventory the locked build graph for this target, not a claim of static linkage per crate.
    raw = subprocess.check_output(["cargo", "metadata", "--locked", "--offline",
                                   "--format-version", "1", "--filter-platform", TARGET])
    locked = {p["name"] + "@" + p["version"]: p.get("checksum")
              for p in tomllib.loads(Path("Cargo.lock").read_text())["package"]}
    items = {}
    for pkg in json.loads(raw)["packages"]:
        key = pkg["name"] + "@" + pkg["version"]
        if pkg["source"]:
            items[key] = dict(license=pkg["license"], source=pkg["source"], checksum=locked[key])
            require(pkg["license"] and locked[key], key)
    return items


def compose(trial, rev):
    require(subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip() == rev,
            "build from the pinned checkout")
    files = read_members(trial)
    manifest = json.loads(files["manifest.json"])
    require(manifest["commit"] == rev and manifest["target"] == TARGET, "trial revision")
    require(manifest["lock_sha256"] == digest(Path("Cargo.lock").read_bytes()), "Cargo.lock")
    require(manifest["sha256"] == {k: digest(v) for k, v in files.items()
                                   if k != "manifest.json"}, "trial contents")
    extras = subprocess.check_output(["git", "ls-files", "-z", "--", *EXTRA]).decode().split("\0")
    for path in filter(None, extras):
        files[path] = subprocess.check_output(["git", "show", f"{rev}:{path}"])
    docs = ["SUPPORT.md", "START.md"]
    if CHANNEL[manifest["version"]] in ("release-candidate", "stable"):
        docs.extend(("LIBRARIES.md", "CHANGES.md"))
    for name in docs:
        folder = "stage83build" if manifest["version"] == "1.0.0-rc.2" and name != "START.md" else "stage72"
        if manifest["version"] == "1.0.0" and name != "START.md":
            folder = "release"
        files[name] = subprocess.check_output(["git", "show", f"{rev}:experiments/{folder}/{name}"])
    if CHANNEL[manifest["version"]] == "stable":
        files["RIGHTS.md"] = subprocess.check_output(["git", "show", f"{rev}:RIGHTS.md"])
    files["dependencies.json"] = encode(dependencies())
    version = manifest["version"]
    release = dict(schema=1, commit=rev, version=version, target=TARGET, channel=CHANNEL[version],
                   trial_sha256=digest(trial), sha256={k: digest(v) for k, v in files.items()})
    files["release.json"] = encode(release)
    return archive(files)


def verify(blob, expected):
    require(digest(blob) == expected, "external release digest")
    files = read_members(blob)
    for name in ["xdl", "release.json", "manifest.json", "dependencies.json", "START.md",
                 "SUPPORT.md", "examples/stage54bind/local/package.toml", "examples/stage63/budgets.xdlt"]:
        require(name in files, name)
    release = json.loads(files["release.json"])
    if release.get("channel") in ("release-candidate", "stable"):
        require({"LIBRARIES.md", "CHANGES.md"} <= files.keys(), "candidate notes")
    if release.get("channel") == "stable":
        require(files.get("RIGHTS.md", b"").strip(), "missing distribution scope")
    meta = json.loads(files["manifest.json"])
    require(meta.get("version") in CHANNEL and release["schema"] == 1 and release["target"] == meta["target"] == TARGET
            and release["commit"] == meta["commit"] and release["version"] == meta["version"]
            and release["channel"] == CHANNEL[meta["version"]], "release identity")
    require(release["sha256"] == {k: digest(v) for k, v in files.items()
                                  if k != "release.json"}, "changed release content")
    inner = {k: files[k] for k in meta["sha256"]}
    require({k: digest(v) for k, v in inner.items()} == meta["sha256"], "changed trial content")
    require(digest(archive({**inner, "manifest.json": files["manifest.json"]}))
            == release["trial_sha256"], "inner kit")
    return files


def install(files, root):
    root.mkdir(parents=True, exist_ok=False)
    for name, data in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as out:
            out.write(data)
        path.chmod(0o755 if name in ("xdl", "xumi") else 0o644)
