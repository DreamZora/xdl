"""Reproduce the independent checks, then replay all six full project variants."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.stage78lang.replay import digest, require

from . import CANDIDATE, FORMATS, HERE, ROOT
from .evidence import errors, inject, prove
from .precision import POINTS, exercise
from .projects import evaluate

PROJECTS = {"MeterTx": ("manual", "library"), "Conv": ("original", "narrow", "manual", "library")}


def inputs(root):
    # The experiment stores these exact archive keys, including the old filenames.
    return {path.with_suffix(".xdl").name: digest(path) for path in (
        root / "std/XRoundEven.xdl", root / "std/XNarrow.xdl", HERE / "Pair.xum", HERE / "Probe.xum")}


def validate(data):
    require(data["prove"]["pair"] == [list(p) for p in POINTS], "unproved parameter point")
    require(len(data["errors"]) == 5 and len(data["inject"]) == 4, "missing diagnostics")
    for params, row in zip(POINTS, data["precision"], strict=True):
        require(list(params) == row["params"] and row["cost"].keys() == FORMATS.keys(), row["params"])
        require(all(c["flops"] == 0 for c in row["cost"].values()), row["cost"])
        paths = row["paths"]
        require(set(paths) == {"interpreter"} | {
            f"{f}-{s}" for f in FORMATS for s in ("raw", "flat")}, paths)
        require(set(paths.values()) == set(row["profiles"]), paths)
        require(all(paths[f + "-raw"] == paths["interpreter"] for f in ("v", "sv", "rtlil")), paths)
        require(all(p["missing"]["inexact"] == 0 for p in row["profiles"].values()), paths)
    if "projects" not in data:
        return
    for name, arms in PROJECTS.items():
        project = data["projects"][name]
        require(set(arms) == set(project), (arms, project.keys()))
        require(len({p["vectors"] for p in project.values()}) == 1, name + " stimuli differ")
        for row in project.values():
            require(row["samples"] == (6770 if name == "Conv" else 4100), row)
            require(row["hardware"].keys() == FORMATS.keys(), name)
        for fmt in FORMATS:
            require(len({p["hardware"][fmt]["flops"] for p in project.values()}) == 1,
                    (name, fmt, "state changed"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT / "target/release/xumi")
    parser.add_argument("--root", type=Path, default=CANDIDATE)
    parser.add_argument("--quick", action="store_true", help="omit full project replays")
    parser.add_argument("--write", type=Path, help="save results for comparison")
    parser.add_argument("--check", action="store_true", help="compare against the archived run")
    args = parser.parse_args()
    exe, root = args.compiler.resolve(), args.root.resolve()
    data = dict(files=inputs(root))
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        for check in (errors, inject, prove):
            data[check.__name__] = check(work, exe, root)
        data["precision"] = [exercise(work / str(i), exe, root, *point)
                             for i, point in enumerate(POINTS)]
        if not args.quick:
            data["projects"] = {
                name: {arm: evaluate(work / (name + arm), exe, root, name, arm) for arm in arms}
                for name, arms in PROJECTS.items()}
    validate(data)
    if args.write:
        args.write.write_text(json.dumps(data, sort_keys=True, indent=2) + "\n")
    if args.check:
        archived = json.loads((HERE / "results.json").read_bytes())
        if args.quick:
            del archived["projects"]
        for key, value in data.items():
            require(archived[key] == value, "differs from archive: " + key)
    print("PASS", len(POINTS), "parameter points, 9 negative tests,",
          0 if args.quick else 6, "project replays")


if __name__ == "__main__":
    main()
