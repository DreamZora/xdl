"""Recheck the original controls, not merely the existence of their summaries."""
from pathlib import Path

from ..stage72 import digest, encode, require
from ..stage82 import compare
from ..stage82audit.__main__ import expected, timing_digest
from ..stage83build import read
from ..stage83edge.__main__ import review

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
ERRORS = {
    "75931dd75d441c44789eebe7b3fd6dbfbb5aaade1592c72ee6d332d8465aea99": "PatchTop.xdl:16:49: E_NAME:",
    "5b050c298a8b5dad2965f53c9e93cca7f190c143534898d06a7bd4ad19e09a9e": "PatchFlow.xdl:12:22: E_RESET:",
}
PHYSICAL = ("t1", "t2", "t3")


def check(data, receipt):
    build, replica = receipt["builds"]
    require(build == replica and data["package"] == build["package"], "build mismatch")
    exe, jit = build["programs"]["static"], build["programs"]["orc"]
    previous = receipt["baseline"]["compiler"]
    require(exe == data["package"]["compiler"] and len({exe, jit, previous}) == 3,
            "wrong program")
    require(data["edge"]["programs"] == [previous, exe], "map programs")
    review(data["edge"])
    require(data["errors"].keys() == ERRORS.keys(), "missing author failure")
    for rev, msg in ERRORS.items():
        item = data["errors"][rev]
        require(item["stderr"].startswith(msg) and item["exit"] == 1 and not item["stdout"]
                and len(item["sources"]) == 3, "author diagnostic")
    summary = compare(data["projects"], exe, jit)
    require(tuple(sorted(data["timing"])) == PHYSICAL, "timing flows")
    physical = {}
    for key, row in data["timing"].items():
        identity = row["identity"] if key == "t2" else row
        require(identity["compiler"] == exe, "timing compiler")
        if key == "t2":
            old = read(ROOT/"stage82t2/results.json")["identity"]
            require(identity == dict(old, compiler=exe), "timing tools or liberty")
        physical[key] = timing_digest(key, row)
    require(physical == expected(), "physical observations")
    require(data["clocks"] == read(ROOT/"stage82t1/global_clocks.json"), "clock coverage")
    require(data["summary"] == dict(summary, physical=physical), "stale summary")
    return dict(**data["summary"], package=data["package"], evidence=digest(encode(data)))
