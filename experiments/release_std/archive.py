"""Recompute references for the pinned release without invoking the toolchain."""
import argparse
import json
from pathlib import Path

from xdl_tools.coverage import require
from . import HERE
from .full import BASE, VERSION, check

BUILD = HERE.parent / "release/build.json"
ARCHIVE = HERE / "results.json"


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
    print(review(json.loads(parser.parse_args().record.read_bytes())))
