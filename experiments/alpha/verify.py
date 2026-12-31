"""Match the release archives to a trusted revision before executing any relink or test."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import tomllib

from experiments.iteration.standalone import CASES, MEMBERS, PUBLIC
from experiments.release_bom import INDEX, LIBC, SOURCES, SUMMARY, sums
from experiments.stage72 import TARGET, digest, encode, read_members, require
from . import addon, hashes, inputs, manifest, rights


def vendor(files, locked):
    prefix = "source/vendor/"
    expected = {}
    for pkg in locked:
        if "checksum" not in pkg:
            continue
        base = f'{prefix}{pkg["name"]}-{pkg["version"]}/'
        index = base + ".cargo-checksum.json"
        meta = json.loads(files[index])
        require(meta["package"] == pkg["checksum"], f"vendor package: {base}")
        expected[index] = digest(files[index])
        expected.update({base + name: sha for name, sha in meta["files"].items()})
    return expected


def review(release, kit, materials):
    with TemporaryDirectory() as temp:
        fixed, code, config = inputs(release, Path(temp))
    require(kit.keys() == fixed.keys() | {"dependencies.json", "release.json", release.compiler}, "kit membership")
    for group, given in ((fixed, kit), (code, materials)):
        for name, data in group.items():
            require(given.get(name) == data, f"wrong source or notice: {name}")

    meta = json.loads(kit["release.json"])
    report = json.loads(materials["inventory.json"])
    for key, value in manifest(release).items():
        require(meta[key] == report[key] == value, key)
    require(meta["commit"] == report["revision"] == release.commit, "mixed source revisions")
    require(meta["sha256"] == hashes({k: v for k, v in kit.items() if k != "release.json"}), "kit inventory")
    require(meta["libraries"] == PUBLIC and meta["features"] == config["features"]["default"]
            and meta["lock_sha256"] == digest(code["source/Cargo.lock"]), "release scope")

    items = report["files"]
    require(items == hashes({k: v for k, v in materials.items() if k != "inventory.json"}), "material inventory")
    lock = tomllib.loads(code["source/Cargo.lock"].decode())["package"]
    vendored = vendor(materials, lock)
    require(vendored == {k: v for k, v in items.items() if k.startswith("source/vendor/")}, "vendored files")
    offline = "source/.cargo/offline.toml"
    require(tomllib.loads(materials[offline].decode()) == {
        "source": {"crates-io": {"replace-with": "vendored-sources"}, "vendored-sources": {"directory": "vendor"}}
    }, "offline dependency root")
    require({k[6:]: v for k, v in items.items() if k.startswith("glibc/")} == SOURCES, "glibc sources")
    require({k for k in items if not k.startswith(("notices/", "glibc/", "objects/"))}
            == code.keys() | vendored.keys() | {offline, "args.json"}, "unexpected build material")

    links = report["link"]
    deps = json.loads(kit["dependencies.json"])
    require(report["compiler"] == meta["sha256"][release.compiler] and meta["rustc"] == links["rustc"].splitlines()[0],
            "compiler identity")
    require(deps == {key: {field: data[field] for field in ("source", "license", "checksum")}
                     for key, data in links["cargo"].items()}, "target dependency graph")
    locked = {p["name"] + "@" + p["version"]: p for p in lock}
    for key, data in deps.items():
        require(all(data[k] == locked[key][k] for k in ("checksum", "source")), f"unlocked package: {key}")
    for group in ("rust", "system", "common", *("cargo/" + k for k in deps)):
        require(any(k.startswith(f"notices/{group}/") for k in items), f"missing notice: {group}")
    args = json.loads(materials["args.json"])
    objects = [arg for arg in args if arg.endswith(".rcgu.o")]
    require(objects and len(objects) == len(set(objects)) and set(objects) == links["objects"].keys()
            == {k for k in items if k.startswith("objects/")} and "-static-pie" in args and
            links["system"]["libc.a"]["version"] == LIBC, "link inputs")
    return dict(compiler=report["compiler"], rustc=meta["rustc"], target=TARGET,
                kit_files=len(kit), material_files=len(materials), packages=len(deps),
                vendored_packages=sum("checksum" in p for p in lock), objects=len(objects),
                notices=sum(name.startswith("notices/") for name in items))


def verify(release, reference, dist):
    """Verify downloaded data without executing it; reference must be independently obtained."""
    require(not reference.samefile(dist / INDEX), "supply a separate trusted SHA256SUMS")
    trusted = reference.read_bytes()
    require((dist / INDEX).read_bytes() == trusted, "different SHA256SUMS")
    raw = (dist / SUMMARY).read_bytes()
    report = json.loads(raw)
    require(raw == encode(report) and report["archives"].keys() == set(release.archives)
            and sums(report) == trusted and report["commit"] == release.commit and report["builds"] == 2
            and report["version"] == release.version and report["tag"] == release.tag
            and report["rights"] == rights(release) and report["relink"]["version"] == release.version
            and report["isolation"]["version"] == release.compiler + " " + release.version,
            "wrong verification record")
    archives = {k: (dist / k).read_bytes() for k in release.archives}
    require(hashes(archives) == report["archives"], "unrecognized download")
    if release.addon:
        addon.check(release, archives[release.addon])
    inventory = review(release, read_members(archives[release.kit]), read_members(archives[release.materials]))
    require(inventory == report["inventory"] and report["relink"]["compiler"] == inventory["compiler"]
            and set(report["isolation"]["modules"]) == MEMBERS
            and report["isolation"]["designs"].keys() == CASES.keys(), "wrong acceptance record")
    return inventory
