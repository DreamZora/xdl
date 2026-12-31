"""Inventory local delivery inputs. This does not decide redistribution terms."""
import io
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tarfile
import tomllib

from ..stage18.source import revision
from ..stage72 import TARGET, digest, require, verify

NOTICES = re.compile(r"licen[cs]e|copyright|notice|copying|patents", re.I)


def output(*args, **kwargs):
    return subprocess.check_output(args, text=True, **kwargs).strip()


def check_tree(root, files):
    """Reject additions, substitutions and symlinks, including symlink directories."""
    require(root.is_dir() and not root.is_symlink(), str(root))
    expected = {Path(name) for name in files}
    expected.update(parent for name in files for parent in Path(name).parents
                    if parent != Path("."))
    actual = {p.relative_to(root) for p in root.rglob("*")}
    require(actual == expected, f"file set: {actual ^ expected}")
    for name in sorted(actual):
        path = root / name
        require(not path.is_symlink(), str(path))
        if str(name) in files:
            mode = path.stat().st_mode
            require(stat.S_ISREG(mode) and stat.S_IMODE(mode) ==
                    (0o755 if str(name) in ("xdl", "xumi") else 0o644)
                    and path.read_bytes() == files[str(name)], str(path))
        else:
            require(path.is_dir(), str(path))


def source_path(name, version):
    if name == "README.md":
        return "experiments/stage18/QUICKSTART.md"
    if name.endswith(".md") and "/" not in name:
        folder = "stage83build" if version == "1.0.0-rc.2" and name != "START.md" else "stage72"
        return f"experiments/{folder}/{name}"
    return name


def kit(dist, rev, expected, tree):
    """Verify from two external pins. Use the same archived inputs as stage 18."""
    require(revision(rev) == rev, "use a full commit ID")
    blob = (dist / "xdl-linux-x86_64.tar.gz").read_bytes()
    files = verify(blob, expected)
    manifest = json.loads(files["manifest.json"])
    release = json.loads(files["release.json"])
    require(release["commit"] == rev, "wrong revision")
    require(digest((dist / "trial.tar.gz").read_bytes()) == release["trial_sha256"], "trial")
    check_tree(dist / "kit", files)

    paths = {name: source_path(name, manifest["version"]) for name in files
             if name not in {"xdl", "manifest.json", "dependencies.json", "release.json"}}
    snapshot = subprocess.check_output(["git", "archive", rev, "Cargo.toml", "Cargo.lock",
                                        "build.rs", "src", "examples/*.rs", "stdlib",
                                        *paths.values()])
    with tarfile.open(fileobj=io.BytesIO(snapshot)) as data:
        data.extractall(tree, filter="data")
    for name, source in paths.items():
        require((tree / source).read_bytes() == files[name], name)
    config = tomllib.loads((tree / "Cargo.toml").read_text())
    require(config["package"]["version"] == manifest["version"] and
            config["features"]["default"] == manifest["features"], "manifest")
    require(digest((tree / "Cargo.lock").read_bytes()) == manifest["lock_sha256"], "lock")
    require(manifest["rustc"] == output("rustc", "-V"), "rustc changed")
    binary = dist / "kit/xdl"
    elf = output("readelf", "-d", "-l", "-h", binary, env=dict(os.environ, LC_ALL="C"))
    require("NEEDED" not in elf and "INTERP" not in elf and "X86-64" in elf, "static ELF")
    root = output("git", "ls-tree", "--name-only", rev).splitlines()
    return files, dict(
        commit=rev, archive_sha256=expected, trial_sha256=release["trial_sha256"],
        target=TARGET, version=manifest["version"], features=manifest["features"],
        lock_sha256=manifest["lock_sha256"], files={k: digest(v) for k, v in files.items()},
        root_license_files=[name for name in root if NOTICES.search(name)],
        package_license=config["package"].get("license"),
        package_license_file=config["package"].get("license-file"),
        shipped_license_files=[name for name in files if NOTICES.search(Path(name).name)],
        elf_comments=[row.split("]", 1)[1].strip() for row in
                      output("readelf", "-p", ".comment", binary).splitlines() if "]" in row],
    )


def crate_materials(crate, source, checksum):
    """Read notices from the locked archive and verify Cargo's unpacked source."""
    raw = crate.read_bytes()
    require(digest(raw) == checksum, f"crate digest: {crate.name}")
    members, materials = set(), {}
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tar:
        for ent in tar:
            path = Path(ent.name)
            require(ent.isfile() and path.parts[0] == source.name and ".." not in path.parts
                    and path not in members, ent.name)
            members.add(path)
            data = tar.extractfile(ent).read()
            local = source.parent / path
            require(local.is_file() and local.read_bytes() == data, str(path))
            if NOTICES.search(path.name):
                materials[str(path.relative_to(source.name))] = data
    local_files = set()
    for path in source.rglob("*"):
        require(not path.is_symlink(), str(path))
        if path.is_file() and path != source / ".cargo-ok":
            local_files.add(path.relative_to(source.parent))
    require(members == local_files, f"unpacked inventory: {source.name}")
    require(materials and all(materials.values()), f"missing notices: {source.name}")
    return materials


def inventory(tree, declared, notices):
    """Recompute dependencies.json, retaining the ID-to-registry-key relation."""
    locked = {p["name"] + "@" + p["version"]: p for p in
              tomllib.loads((tree / "Cargo.lock").read_text())["package"]}
    graph = json.loads(output("cargo", "metadata", "--locked", "--offline", "--format-version",
                              "1", "--filter-platform", TARGET, cwd=tree))
    keys, entries = {}, {}
    for pkg in graph["packages"]:
        key = f'{pkg["name"]}@{pkg["version"]}'
        if pkg["source"] is None:
            require(pkg["id"] == graph["resolve"]["root"], f"unlisted local crate: {key}")
            continue
        source = Path(pkg["manifest_path"]).parent
        archive = source.parents[2] / "cache" / source.parent.name / f"{source.name}.crate"
        row = dict(license=pkg["license"], source=pkg["source"], checksum=locked[key]["checksum"])
        require(row["license"] and row["source"] == locked[key]["source"] and
                key not in entries and row == declared.get(key), key)
        keys[pkg["id"]] = key
        entries[key] = row
        for name, data in crate_materials(archive, source, row["checksum"]).items():
            notices[f"cargo/{key}/{name}"] = data
    require(entries == declared, "package dependency set")
    return keys, graph["resolve"]["root"]
