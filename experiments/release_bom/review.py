"""Recheck the published pair without executing any code from either archive."""
import argparse
import json
from pathlib import Path

from ..stage72 import TARGET, digest, encode, read_members, require
from . import LIBC, SOURCES, safe

HERE = Path(__file__).resolve().parent


def review(kit, materials):
    receipt = json.loads((HERE / "receipt.json").read_bytes())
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
    require(report["compiler"] == receipt["compiler"] == digest(program["xdl"]) and
            report["revision"] == receipt["revision"] == release["commit"] and
            report["target"] == release["target"] == TARGET and
            report["version"] == release["version"] == "1.0.0", "program does not match")
    require(program["RIGHTS.md"] == files["source/RIGHTS.md"], "rights differ")
    dependencies = json.loads(program["dependencies.json"])
    links = report["link"]
    require(dependencies == {k: {f: v[f] for f in ("checksum", "license", "source")}
                             for k, v in links["cargo"].items()}, "different dependencies")
    require(set(links["objects"]) == {s for s in files if s.startswith("objects/")} and
            links["system"]["libc.a"]["version"] == LIBC, "link inputs")
    return dict(archive=receipt["archive"], objects=len(links["objects"]), packages=len(dependencies),
                notices=sum(k.startswith("notices/") for k in files), compiler=receipt["compiler"])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("kit", type=Path)
    cli.add_argument("materials", type=Path)
    args = cli.parse_args()
    print(encode(review(args.kit.read_bytes(), args.materials.read_bytes())).decode(), end="")
