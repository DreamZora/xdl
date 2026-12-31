"""Recompute references for the pinned release without invoking the toolchain."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from xumi_tools.coverage import require
from xumi_tools.project import encoded
from ..stage75 import recheck
from ..stage83mig import library, read
from ..stage83mig.recover import FAILURE
from . import HERE
from .full import BASE, VERSION, check

BUILD = HERE.parent / "release/build.json"
ARCHIVE = HERE / "results.json"


def suite_hashes(stamps):
    """Rebuild raw suite digests, changing only declared compiler metadata."""
    result = {}
    for key in recheck.ALL:
        reference = (library.HERE.parent / "stage78mask" / library.UPDATED[key]
                     if key in library.UPDATED else recheck.archive(key))
        row = read(reference)
        if key in library.UPDATED:
            row["tools"]["version"] = f"xdl {VERSION}"
        if key == "round3.batches":
            row["tools"]["xdl"] = f"xdl {VERSION}"
        meta = row["binaries"] if key == "round3.batches" else row if "compiler" in row else row["tools"]
        compiler = "xdl" if key in ("stage46e", "stage46i") else (
            "interpreter" if key == "round3.batches" else "compiler")
        require(compiler in meta, f"missing {key} compiler")
        meta[compiler] = stamps["compiler"]
        if key not in ("stage46e", "stage62flow"):
            require("orc" in meta, f"missing {key} ORC")
            meta["orc"] = stamps["orc"]
        result[key] = sha256(encoded(row)).hexdigest()
    return result


def recovery(record, stamps):
    first = read(HERE / "first-timeout.json")
    require(first["programs"] == read(BUILD)["programs"] and first["initial"] == FAILURE,
            "different initial run")
    require(record == dict(initial=FAILURE, log=first["log"], suites=suite_hashes(stamps)),
            "different first failure or incomplete replay")


def review(data):
    meta = json.loads(BUILD.read_bytes())
    kit = meta["package"]
    require(kit["version"] == VERSION and kit["channel"] == "stable" and
            kit["compiler"] == meta["programs"]["static"], "wrong release")
    expected = dict(baseline=BASE, compiler=kit["compiler"], orc=meta["programs"]["orc"])
    require(data.keys() == {"boundaries", "cross", "library", "numeric"}, "unknown group")
    require(data["library"]["programs"] == expected, "wrong build")
    check(data)
    return expected


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("record", type=Path, nargs="?", default=ARCHIVE)
    parser.add_argument("--recovery", type=Path, default=HERE / "timeout.json")
    args = parser.parse_args()
    stamps = review(read(args.record))
    recovery(read(args.recovery), stamps)
    print(stamps)
