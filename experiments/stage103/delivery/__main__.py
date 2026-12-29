"""Build and audit two private Linux candidates, or verify a pair against the committed receipt."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.patchkit import PACKAGE
from experiments.release_bom import package_name
from experiments.release_bom.replay import replay_verified
from experiments.release_bom.review import review as stable_review
from experiments.stage18.source import revision
from experiments.stage72 import digest, encode, install, read_members, require
from experiments.stage84bom import check_tree

from . import KIT, MATERIALS, VERSION, build_kit, isolate, materials, upgrade, verify

RECEIPT = Path(__file__).resolve().parents[3] / "docs/measurements/stage-103/delivery/receipt.json"


def build_once(rev, out, cache):
    kit = build_kit(rev, out)
    print("Installed", out / "kit/xdl", flush=True)
    blob = materials.build(rev, kit, cache)
    (out / MATERIALS).write_bytes(blob)


def audit(rev, out, old, previous):
    archives = {name: (out / name).read_bytes() for name in (KIT, MATERIALS)}
    kit, materials = (read_members(archives[name]) for name in (KIT, MATERIALS))
    report = verify.review(rev, kit, materials)
    check_tree(out / "kit", kit)
    isolation = isolate.audit(out / "kit")
    migration = upgrade.run(old, out / "kit")
    check_tree(out / "kit", kit)
    relink = replay_verified(kit, materials, VERSION, Path("/usr/lib/x86_64-linux-gnu"))
    return dict(revision=rev, archives={k: digest(v) for k, v in archives.items()},
                inventory=report, controls=verify.controls(rev, kit, previous), relink=relink,
                migration=migration, isolation=isolation)


def build(rev, old, out):
    old_kit = (old / PACKAGE).read_bytes()
    old_materials = (old / package_name(VERSION)).read_bytes()
    stable_review(old_kit, old_materials, version=VERSION)
    previous = read_members(old_kit)
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        install(previous, root / "old")
        install({k: v for k, v in read_members(old_materials).items() if k.startswith("glibc/")}, root / "cache")
        destinations = [out, root / "repeat"]
        with ProcessPoolExecutor(max_workers=2) as pool:
            tasks = [pool.submit(build_once, rev, dest, root / "cache/glibc") for dest in destinations]
            for task in tasks:
                task.result()
        for path in (KIT, MATERIALS):
            require((out / path).read_bytes() == (destinations[1] / path).read_bytes(), f"build drift: {path}")
        reports = [audit(rev, dest, root / "old", previous) for dest in destinations]
        require(reports[0] == reports[1], "audit drift")
        check_tree(root / "old", previous)
    receipt = dict(reports[0], builds=len(reports))
    verify.check_coverage(receipt)
    (out / "receipt.json").write_bytes(encode(receipt))
    return receipt["inventory"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="action", required=True)
    make = modes.add_parser("build")
    make.add_argument("revision", help="trusted Git commit")
    make.add_argument("old", type=Path, help="directory with signed-off 1.0.1 kit and materials archives")
    make.add_argument("out", type=Path, help="new output directory")
    check = modes.add_parser("verify")
    check.add_argument("dist", type=Path, help="candidate directory")
    args = parser.parse_args()
    if args.action == "verify":
        result = verify.read_pair(args.dist, json.loads(RECEIPT.read_bytes()))
    else:
        result = build(revision(args.revision), args.old.resolve(), args.out.resolve())
    print(encode(result).decode(), end="")


if __name__ == "__main__":
    main()
