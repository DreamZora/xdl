"""Recheck the published pair without executing any code from either archive."""
import argparse
import json
from pathlib import Path
import tomllib

from ..stage72 import TARGET, digest, encode, read_members, require
from . import LIBC, SOURCES, VERSIONS, safe

HERE = Path(__file__).resolve().parent


def receipt_path(version):
    require(version in VERSIONS, "unsupported materials version")
    return HERE / ("receipt.json" if version == "1.0.0" else f"receipt-{version}.json")


def check_release(info, revision, version):
    require(version in VERSIONS and info["commit"] == revision and info["version"] == version and
            type(info["schema"]) is int and info["schema"] == 1 and info["target"] == TARGET and
            info["channel"] == "stable", "wrong stable release")
    if version == "1.0.1":
        require("trial_sha256" not in info and not any(
            Path(part).stem == "trial" for name in info["sha256"] for part in Path(name).parts
        ), "unexpected trial content")


def review(kit, materials, *, version="1.0.0"):
    receipt = json.loads(receipt_path(version).read_bytes())
    require(receipt["relinked"] is True, "missing relink check")
    require(digest(materials) == receipt["archive"], "unrecognized companion")
    files = read_members(materials)
    require(len(files) == receipt["files"] and digest(files["inventory.json"]) == receipt["inventory"],
            "inventory differs")
    safe(files)
    report = json.loads(files.pop("inventory.json"))
    require(report["files"] == {k: digest(v) for k, v in files.items()}, "material changed")
    for name, expected in SOURCES.items():
        require(digest(files["glibc/" + name]) == expected, name)
    require(digest(kit) == receipt["kit"], "unexpected engineering kit")
    program = read_members(kit)
    release = json.loads(program["release.json"])
    check_release(release, receipt["revision"], version)
    require(release["sha256"] == {k: digest(v) for k, v in program.items() if k != "release.json"},
            "kit contents")
    manifest = tomllib.loads(files["source/Cargo.toml"].decode())
    require(report["compiler"] == receipt["compiler"] == digest(program["xdl"]) and
            report["revision"] == receipt["revision"] == release["commit"] and
            report["target"] == release["target"] == TARGET and
            report["version"] == manifest["package"]["version"] == version and
            files["README.md"].startswith(f"# XDL {version} ".encode()), "program does not match")
    require(program["RIGHTS.md"] == files["source/RIGHTS.md"], "rights differ")
    dependencies = json.loads(program["dependencies.json"])
    links = report["link"]
    if version == "1.0.1":
        require(release["lock_sha256"] == digest(files["source/Cargo.lock"]) and
                release["features"] == manifest["features"]["default"] and
                release["rustc"] == links["rustc"].splitlines()[0], "different build inputs")
    require(dependencies == {k: {f: v[f] for f in ("checksum", "license", "source")}
                             for k, v in links["cargo"].items()}, "different dependencies")
    args = json.loads(files["args.json"])
    if version == "1.0.1":
        require(links["profile"] == dict(lto="fat", opt_level=2, codegen_units=1, panic="unwind",
                                         relocations="RELR")
                and "-Wl,-z,pack-relative-relocs" in args and "-static-pie" in args
                and any(k.startswith("std-") for k in links["rust_runtime"])
                and all(obj["origin"] == "fat-lto" for obj in links["objects"].values()),
                "release link profile")
    inputs = [k for k in args if k.endswith(".rcgu.o")]
    require(inputs and len(inputs) == len(set(inputs)) and
            set(inputs) == set(links["objects"]) == {s for s in files if s.startswith("objects/")} and
            links["system"]["libc.a"]["version"] == LIBC, "link inputs")
    return dict(archive=receipt["archive"], objects=len(links["objects"]), packages=len(dependencies),
                notices=sum(k.startswith("notices/") for k in files), compiler=receipt["compiler"])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--version", choices=VERSIONS, default="1.0.0")
    cli.add_argument("kit", type=Path)
    cli.add_argument("materials", type=Path)
    args = cli.parse_args()
    print(encode(review(args.kit.read_bytes(), args.materials.read_bytes(), version=args.version)).decode(),
          end="")
