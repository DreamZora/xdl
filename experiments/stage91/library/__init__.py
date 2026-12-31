"""Profile the 1.0.1 library surface independently of the old public inventory."""
from collections import Counter
import json
from pathlib import Path

from ...patch_migration import POINTS
from ...legacy_patch import release_tree
from ...example_history import ROOT as HISTORY
from ...patch_release import COMPILER, digest, encode, require

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
EXPERIMENT = HISTORY / "experiments/stdlib"
REPORT = HERE / "results.json"
STAMP = "b5d4351d6872ce7ca52c7f7c76dc6b7ab319c19f82cdb20342d6bcec71dba15c"
BUILD = json.loads((ROOT / "experiments/patch_release/build.json").read_bytes())
COMPILERS = dict(default=BUILD["python"]["default"]["compiler"], static=COMPILER)
FORMATS = ("sv", "v", "rtlil", "gates")
STANDARD = {"std.flow.XStored", "std.numeric.XExtend", "std.numeric.XNarrow"}


def inventory():
    return json.loads((ROOT / "experiments/release_std/catalog.json").read_bytes())["components"]


def review(data=None):
    with release_tree() as tree:
        return _review(data, tree)


def _review(data, tree):
    report = json.loads(REPORT.read_bytes()) if data is None else data
    views = report["views"]
    require(report["compilers"] == COMPILERS and set(views) == {"standard", "grouped", "trial", "native"},
            "wrong builds or views")
    grouped = views["grouped"]["calls"]
    require(grouped.keys() == inventory().keys() and len(grouped) == 45, "historical coverage")
    require(set(views["standard"]["calls"]) == STANDARD and set(report["promises"]) == POINTS.keys(),
            "wrong stable scope")
    for name, points in POINTS.items():
        require([p["params"] for p in report["promises"][name]] == points, name)
    canonical = {key.split(".")[-1]: key for key in grouped}
    require(len(canonical) == len(grouped), "ambiguous short names")
    distinct = set()
    for view, rows in views.items():
        root = tree / "stdlib" if view == "standard" else EXPERIMENT
        require(rows["keys"] == sorted({k.rsplit(".", 1)[0] for k in rows["calls"]}), view)
        for source, stamp in rows["files"].items():
            path = (root / source).resolve()
            require(path.is_relative_to(root) and digest(path.read_bytes()) == stamp, source)
        for key, row in rows["calls"].items():
            name = key.split(".")[-1]
            item = canonical[name]
            require(row["component"] == item and row["source"] in rows["files"], key)
            require(row["checks"] > 0 and len(row["output_sha256"]) == 64, key)
            if view == "standard":
                require(row["defaults"] in POINTS[name], key)
                continue
            distinct.add(row["source"])
            target = grouped[item]
            require(row["defaults"] == target["defaults"] and row["probe_sha256"] == target["probe_sha256"],
                    f"divergent alias {key}")
            if key != "native.coding.XPopCount":
                require(row["source"] == target["source"], key)
            if view == "grouped":
                collision = key.startswith(("std.flow.", "std.numeric."))
                require(row["mixed_roots"] == ("E_LIBRARY" if collision else "ok"), key)
                if key in STANDARD:
                    expected = "ok" if name == "XStored" else "E_TYPE"
                else:
                    expected = "E_VISIBILITY" if collision else "E_IMPORT"
                require(row["on_standard"] == expected, key)
    counts = {key: len(views[key]["calls"]) for key in views}
    require(counts == dict(standard=3, grouped=45, trial=7, native=8) and len(distinct) == 46, counts)
    examples = report["examples"]
    users = Counter(k for case in examples.values() for k in case["direct"])
    require(users.keys() <= grouped.keys() and users, "wrong example sites")
    require(digest(encode(report)) == STAMP, "record differs from the pinned two-build audit")
    return dict(calls=counts, outputs=len(FORMATS)*sum(counts.values()), experimental_sources=len(distinct),
                trial_only=len(grouped.keys()-STANDARD), stable_points=sum(map(len, POINTS.values())),
                grouped_checks=sum(row["checks"] for row in grouped.values()),
                trial_only_checks=sum(grouped[k]["checks"] for k in grouped.keys()-STANDARD),
                trial_with_where=sum(bool(grouped[k]["where"]) for k in grouped.keys()-STANDARD),
                all_default_checks=sum(r["checks"] for v in views.values() for r in v["calls"].values()),
                stable_checks=sum(p["checks"] for points in report["promises"].values() for p in points),
                example_files=len(examples), referenced=len(users), experimental_referenced=len(users.keys()-STANDARD),
                multiple_files=sum(count > 1 for count in users.values()))
