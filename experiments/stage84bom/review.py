"""Cross-check recorded inventory with independent kit receipts, optionally local notices."""
import argparse
import json
from pathlib import Path

from . import TARGET, check_tree, digest, require
from ..stage72 import encode


def check(record, package, release_raw, f45):
    require(record["schema"] == 1 and record["scope"] == "local-inventory-only", "scope")
    delivery, link = record["delivery"], record["link"]
    release, manifest = json.loads(release_raw), f45["manifest"]
    for k in ("version", "commit"):
        require(delivery[k] == release[k] == package[k] == manifest[k], k)
    require(delivery["target"] == manifest["target"] == release["target"] == TARGET and
            delivery["lock_sha256"] == manifest["lock_sha256"] and
            delivery["features"] == manifest["features"] and
            delivery["archive_sha256"] == package["sha256"] and
            delivery["trial_sha256"] == release["trial_sha256"] == package["trial"]
            == f45["kit"] and delivery["commit"] == f45["commit"], "build")
    files = delivery["files"]
    require(files == {**release["sha256"], "release.json": digest(release_raw)}
            and len(files) == package["files"]
            and files["manifest.json"] == digest(encode(manifest))
            and files["xdl"] == f45["binaries"]["static"] == package["compiler"]
            == link["binary_sha256"], "delivery")
    claims = {k: {field: row[field] for field in ("license", "source", "checksum")}
              for k, row in link["cargo"].items()}
    require(digest(encode(claims)) == files["dependencies.json"], "dependency declarations")
    materials = record["materials"]
    for key, row in link["cargo"].items():
        require(any(k.startswith(f"cargo/{key}/") for k in materials), key)
        require(set(row["artifacts"]) <= {"host", "target"} and row["sections"] >= 0 and
                (not row["sections"] or "target" in row["artifacts"]), key)
    require(link["xdl_sections"] and any(k.startswith("libstd-") for k in link["rust_runtime"])
            and "rust/COPYRIGHT-library.html" in materials and "libc.a" in link["system"],
            "runtime")
    for row in link["system"].values():
        require("system/" + row["package"] + "/copyright" in materials, row["package"])


def review(record, receipts, local=None):
    if (receipts / "results.json").is_file():
        first, second = json.loads((receipts / "results.json").read_bytes())["builds"]
        require(first == second, "different builds")
        package = first["package"]
        expected = first["f45"]
    else:
        prior = json.loads((receipts / "unified.json").read_bytes())
        package, expected = prior["package"], prior["reports"]["f45"]
    raw = (receipts / "f45.json").read_bytes()
    require(expected == digest(raw), "stale F45 receipt")
    check(record, package, (receipts / "release.json").read_bytes(),
          json.loads(raw))
    if local:
        files = {str(p.relative_to(local)): p.read_bytes() for p in local.rglob("*")
                 if p.is_file() and not p.is_symlink()}
        check_tree(local, files)
        require({k: digest(v) for k, v in files.items()} == record["materials"],
                "local material set")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("record", type=Path)
    cli.add_argument("receipts", type=Path)
    cli.add_argument("--materials", type=Path)
    args = cli.parse_args()
    data = args.record.read_bytes()
    review(json.loads(data), args.receipts, args.materials)
    print(digest(data))


if __name__ == "__main__":
    main()
