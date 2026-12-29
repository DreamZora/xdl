"""Verify the 1.0.1 receipts and prepare or recheck private release downloads."""
import argparse
from pathlib import Path

from .. import f54_fix, patch_matrix, patch_migration, patch_systems, verified_ram
from ..f62verify.initial import HERE as INITIAL
from ..independent_replay import report as timing
from ..verified_system import audit as hx8k
from ..release_bom import package_name, review as materials
from ..stage72 import TARGET, digest, encode, require
from ..stage83systems import read
from . import COMPILER, HERE, PACKAGE, REV, VERSION, installation, modules, record, verify

ROOT = HERE.parents[1]
COMPANION = package_name(VERSION)
INDEX = "SHA256SUMS"
SUMMARY = "verification.json"


def audit():
    build = read(HERE / "build.json")
    package = build["package"]
    installation(package, build["isolation"])
    matrix = patch_matrix.review(read(patch_matrix.HERE / "results.json"), REV)
    static = build["python"]["static"]
    default = build["python"]["default"]
    names = modules()
    require(build["modules"] == digest(encode(names)) and len(names) == static["modules"] and
            static == dict(default, compiler=COMPILER) and default["compiler"] == matrix["hashes"]["default"]
            and len(static["groups"]) == 6 and static["complete"] is True
            and all(g["complete"] is True and g["exit"] == 0 and g["tests"] > 0 and
                    g["modules"] == len(names[i::6]) for i, g in enumerate(static["groups"]))
            and sum(g["tests"] for g in static["groups"]) == static["tests"], "incomplete suite")
    migration_file = patch_migration.HERE / "results.json"
    migration_record = read(migration_file)
    migration = patch_migration.review(migration_record)
    require(migration["compiler"] == COMPILER and migration_record["kits"][VERSION]["commit"] == REV,
            "wrong migration target")
    systems = patch_systems.audit()
    require(systems == read(patch_systems.HERE / "results/summary.json") and
            all(package[k] == v for k, v in systems["new"].items()), "different system kit")
    ram_file = verified_ram.HERE / "results-1.0.1.json"
    ram = read(ram_file)
    verified_ram.audit(ram, COMPILER, version=VERSION)
    memory = dict(dialect=ram["dialect"], mask=ram["masked"]["extra"], dual=ram["dual"]["interpreter"])
    processor = hx8k.review(read(hx8k.HERE / "results.json"), COMPILER)
    jit = matrix["hashes"]["jit"]
    experimental = f54_fix.audit_patch(COMPILER, jit)
    replay = timing.complete()
    replay["combined"].pop("points")  # Reconstructed on demand from every raw request.
    replay["final"].pop("points")
    manifests = [INITIAL / "manifest.json", timing.HERE / "writes.json"] + [
        timing.HERE / "fixed" / name / "manifest.json" for name in timing.BLOCKS] + [
        timing.HERE / name / "manifest.json" for name in (*timing.BLOCKS, "control")]
    companion_file = materials.receipt_path(VERSION)
    bom = read(companion_file)
    require(bom["compiler"] == COMPILER and bom["kit"] == package["sha256"]
            and bom["revision"] == REV and bom["relinked"] is True, "wrong companion")
    sources = [HERE/"build.json", patch_matrix.HERE/"results.json", patch_systems.HERE/"results/summary.json",
               migration_file, ram_file, hx8k.HERE/"results.json", *manifests, companion_file,
               f54_fix.HERE/"results-1.0.1.json.gz", f54_fix.HERE/"locks-1.0.1.json"]
    return dict(kit=package, platform=TARGET, files={PACKAGE: package["sha256"], COMPANION: bom["archive"]},
                receipts={str(p.relative_to(ROOT)): digest(p.read_bytes()) for p in sources},
                python=static, rust=matrix["profiles"], aliases=matrix["aliases"], jit=jit,
                systems=dict(cases=systems["cases"], limits=systems["limits"], video=systems["video"]),
                migration=migration, devices={"HX1K-TQ144": memory, "HX8K-CT256": processor},
                experimental_only=experimental, engine_checks=replay["controls"],
                performance=replay)


def index(report):
    files = dict(report["files"])
    files[SUMMARY] = digest(encode(report))
    return "".join(f"{sha}  {name}\n" for name, sha in sorted(files.items())).encode()


def verify_files(root, report):
    require((root / INDEX).read_bytes() == index(report) and
            (root / SUMMARY).read_bytes() == encode(report), "unexpected download metadata")
    files = {name: (root / name).read_bytes() for name in report["files"]}
    require({name: digest(blob) for name, blob in files.items()} == report["files"], "wrong archive")
    contents = verify(files[PACKAGE], report["kit"]["sha256"], REV)
    require(digest(contents["xdl"]) == COMPILER, "replaced compiler")
    return materials.review(files[PACKAGE], files[COMPANION], version=VERSION)


def stage(work, out, report):
    require(record(work, read(HERE / "build.json")["python"]["default"]["compiler"]) == read(HERE / "build.json"),
            "changed rebuild")
    first, second = (work / x / COMPANION for x in ("materials", "materials-two"))
    require(not first.samefile(second) and first.read_bytes() == second.read_bytes(), "companion rebuild")
    out.mkdir()
    (out / PACKAGE).write_bytes((work / "one/dist" / PACKAGE).read_bytes())
    (out / COMPANION).write_bytes(first.read_bytes())
    (out / INDEX).write_bytes(index(report))
    (out / SUMMARY).write_bytes(encode(report))
    return verify_files(out, report)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--stage", type=Path, nargs=2, metavar=("WORK", "NEW_DIRECTORY"))
    mode.add_argument("--verify-assets", type=Path)
    args = cli.parse_args()
    evidence = audit()
    if args.stage:
        print(stage(args.stage[0].resolve(), args.stage[1], evidence))
    elif args.verify_assets:
        print(verify_files(args.verify_assets, evidence))
    else:
        print(encode(evidence).decode(), end="")
