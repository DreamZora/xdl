"""Review the recorded smoke runs and both F45 receipts without executing binaries."""
import argparse
from pathlib import Path
import shutil

from ..stage72 import digest, encode, require
from . import MASK, RC1, read, verify_evidence, verify_quick

FILES = {
    "results.json": "results.json",
    "short.json": "two/mcu-short/short.json",
    "mismatch.log": "mismatch.log",
    "isolation.json": "one/dist/isolation.json",
    "release.json": "one/dist/kit/release.json",
    "f45.json": "one/f45.json",
    **{name + ".json": f"two/{name}-short/results.json" for name in ("mcu", "npu", "fpga")},
}


def audit(root):
    record = read(root / "results.json")
    prior = read(RC1 / "unified.json")
    previous = read(RC1 / "f45.json")
    require(record["baseline"] == prior["package"]
            and digest(encode(previous)) == prior["reports"]["f45"], "wrong RC1 evidence")
    one, two = record["builds"]
    require(one == two, "different build receipts")
    meta = one["package"]
    release = read(root / "release.json")
    f45 = read(root / "f45.json")
    verify_evidence(meta["commit"], meta, release, f45, read(root / "isolation.json"))
    libs = {k: v for k, v in release["sha256"].items() if k.startswith("stdlib/")}
    require(one["f45"] == digest((root / "f45.json").read_bytes())
            and one["release"] == digest((root / "release.json").read_bytes())
            and one["programs"] == f45["binaries"]
            and one["lock"] == f45["manifest"]["lock_sha256"]
            and one["rustc"] == f45["manifest"]["rustc"]
            and one["libraries"] == dict(files=len(libs), mask=libs[MASK], sha256=digest(encode(libs))),
            "stale build receipt")
    mixed = (root / "mismatch.log").read_text().splitlines()
    require(mixed == [
        "static swap rejected by independent receipt",
        f"default {previous['binaries']['default'][:12]} rejected at --version",
        f"default {one['programs']['orc'][:12]} rejected at E_TARGET",
        f"orc {one['programs']['default'][:12]} rejected at E_TARGET",
    ], "missing executable mismatch")
    reports = {k: root / f"{k}.json" for k in ("mcu", "npu", "fpga")}
    require(record["quick"] == {k: digest(p.read_bytes()) for k, p in reports.items()}, "quick receipts")
    verify_quick(meta, short=read(root / "short.json"), **{k: read(p) for k, p in reports.items()})
    return record


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("archive", type=Path)
    cli.add_argument("--from-work", type=Path, help="collect the verified outputs in a new archive directory")
    args = cli.parse_args()
    if args.from_work:
        args.archive.mkdir()
        for name, source in FILES.items():
            shutil.copyfile(args.from_work / source, args.archive / name)
    result = audit(args.archive)
    print("Verified archived records for", result["builds"][0]["package"]["commit"])


if __name__ == "__main__":
    main()
