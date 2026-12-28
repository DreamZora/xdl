"""Rebuild a trusted XDL kit, collect local review material and compare an optional audit."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage72 import encode
from . import check_tree, digest, inventory, kit, require
from .link import link_report


def audit(dist, revision, expected, out):
    out.mkdir(parents=True, exist_ok=False)
    with TemporaryDirectory(dir=out) as temp:
        tree = Path(temp)
        files, delivery = kit(dist, revision, expected, tree)
        notices = {}
        packages = json.loads(files["dependencies.json"])
        keys, project = inventory(tree, packages, notices)
        links = link_report(tree, out, files, keys, project, notices)
        for key, record in links["cargo"].items():
            record.update(packages[key])

    for name, data in notices.items():
        require(data, name)
        path = out / "materials" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        path.chmod(0o644)
    check_tree(out / "materials", notices)
    check_tree(dist / "kit", files)
    report = dict(schema=1, scope="local-inventory-only", delivery=delivery, link=links,
                  materials={name: digest(data) for name, data in notices.items()})
    raw = encode(report)
    (out / "inventory.json").write_bytes(raw)
    return raw


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--dist", required=True, type=Path)
    cli.add_argument("--revision", required=True, help="full trusted SHA-256 Git commit")
    cli.add_argument("--archive-sha256", required=True, help="independently supplied SHA-256")
    cli.add_argument("--out", required=True, type=Path, help="new local output directory")
    cli.add_argument("--compare", type=Path, help="also require exact archived inventory")
    args = cli.parse_args()
    reference = args.compare.read_bytes() if args.compare else None
    raw = audit(args.dist.resolve(), args.revision, args.archive_sha256, args.out.absolute())
    if reference is not None:
        require(reference == raw, "archived inventory differs")
    print(digest(raw))


if __name__ == "__main__":
    main()
