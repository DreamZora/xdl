"""Recheck committed 1.0 evidence. Optionally stage or verify the exact private release assets."""
import argparse
from pathlib import Path

from .. import release_migration as migration
from .. import release_tools as tools
from ..release_bom import PACKAGE as MATERIALS, review as materials
from ..release_perf import report as perf
from ..release_std import archive as library
from ..release_systems import archive as systems
from ..stage72 import digest, encode, require, verify
from ..stage83systems import read
from .acceptance import REPORT, audit, verify_matrix
from .build import HERE, pair

KIT = "xdl-1.0.0-linux-x86_64.tar.gz"
SUMMARY = "verification.json"
INDEX = "SHA256SUMS"


def audit_release():
    info = read(HERE / "build.json")
    meta = info["package"]
    sha = meta["compiler"]
    core = read(REPORT)
    checks = audit(core, info)
    matrix = read(HERE / "matrix.json")
    checks["rust"] = verify_matrix(matrix, core, info)
    checks["python"] = matrix["installed_python"]
    checks["aliases"] = matrix["aliases"]
    checks["migration"] = migration.review(read(migration.HERE / "results.json"), info)
    library.review(read(library.ARCHIVE))
    tools.verify(read(tools.HERE / "results.json"), sha)
    folder = systems.HERE / "results"
    require(systems.audit(folder) == read(folder / "summary.json"), "system evidence")
    timings = perf.review(perf.HERE / "results")
    keys = ("requests", "observations", "p95_or_peak", "slower", "repeated", "not_faster")
    checks["performance"] = dict(engines=timings["engine_replies"],
                                 mixed={k: timings["mixed"][k] for k in keys},
                                 edits={k: {n: v[n] for n in ("flags", "p95", "peak", "requests")}
                                        for k, v in timings["edits"].items()})
    companion = read(materials.HERE / "receipt.json")
    require(companion["revision"] == meta["commit"] and companion["compiler"] == sha
            and companion["kit"] == meta["sha256"] and companion["relinked"] is True, "companion")
    receipts = [HERE / "build.json", REPORT, HERE / "matrix.json", library.ARCHIVE,
                migration.HERE / "results.json", tools.HERE / "results.json", folder / "summary.json",
                perf.HERE / "results/manifest.json", materials.HERE / "receipt.json"]
    return dict(version=meta["version"], commit=meta["commit"], channel=meta["channel"],
                platform="x86_64-unknown-linux-gnu", compiler=sha, checks=checks,
                archives={KIT: meta["sha256"], MATERIALS: companion["archive"]},
                receipts={str(p.relative_to(HERE.parents[1])): digest(p.read_bytes()) for p in receipts})


def sums(report):
    items = {**report["archives"], SUMMARY: digest(encode(report))}
    return "".join(f"{sha}  {name}\n" for name, sha in sorted(items.items())).encode()


def verify_assets(root, report):
    require((root / INDEX).read_bytes() == sums(report), "unexpected release checksums")
    require((root / SUMMARY).read_bytes() == encode(report), "wrong verification record")
    for name, expected in report["archives"].items():
        require(digest((root / name).read_bytes()) == expected, "wrong asset: " + name)
    kit = (root / KIT).read_bytes()
    files = verify(kit, report["archives"][KIT])
    require(digest(files["xdl"]) == report["compiler"], "wrong installed compiler")
    return materials.review(kit, (root / MATERIALS).read_bytes())


def stage(work, dest, report):
    require(pair(work, report["commit"]) == read(HERE / "build.json"), "different build")
    src = {KIT: work / "one/dist/xdl-linux-x86_64.tar.gz", MATERIALS: work / "materials" / MATERIALS}
    require(src[MATERIALS].read_bytes() == (work / "materials-two" / MATERIALS).read_bytes(),
            "second materials archive")
    dest.mkdir(parents=True)
    for name, path in src.items():
        (dest / name).write_bytes(path.read_bytes())
    (dest / SUMMARY).write_bytes(encode(report))
    (dest / INDEX).write_bytes(sums(report))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--stage", type=Path, nargs=2, metavar=("WORK", "NEW_DIRECTORY"))
    mode.add_argument("--verify-assets", type=Path)
    args = cli.parse_args()
    report = audit_release()
    if args.stage:
        stage(*args.stage, report)
        print(verify_assets(args.stage[1], report))
    elif args.verify_assets:
        print(verify_assets(args.verify_assets, report))
    else:
        print(encode(report).decode(), end="")
