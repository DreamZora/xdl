"""Recheck the frozen SG13G2 packages with the designated candidate binary."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

from ..stage57sta.reference import digest, require
from ..stage61.__main__ import invoke
from . import HERE, OLD, NEW, cold_start, faults, load, task, verify_trial


def exercise(args):
    args.out.mkdir(parents=True)
    locks = {}
    for old, name, directory in ((True, "legacy.lock", OLD), (False, "current.lock", NEW)):
        out = args.out/name
        invoke([args.compiler, "--extension", directory, "--emit", "extension-lock", "-o", out])
        require(out.read_bytes() == (HERE/name).read_bytes(), f"changed {name}")
        locks[name] = digest(out)
        invoke([*task(args, 3, "related", legacy=old, wrong=True), "--out", args.out/"badlock"],
               2, "changed extension lock")
    require(not (args.out/"badlock").exists(), "broken lock still ran")
    historical = {}
    for mode, error in ((1, "E_PORT: uncertain"), (2, "E_PORT: abandoned"), (3, None)):
        old_dir = args.out/f"old{mode}"
        brief = invoke([*task(args, mode, "related", legacy=True), "--out", old_dir], 2 if error else 0, error)
        historical[str(mode)] = brief if error else brief["status"]
        require(old_dir.is_dir() == (mode == 3), "wrong historical delivery")
    require(historical["3"] == "met", "mode three baseline")
    with ThreadPoolExecutor(3) as pool:
        trials = {(m, k): pool.submit(verify_trial, args, m, k) for m in (1, 2, 3)
                  for k in ("related", "reviewed")}
        results = {f"m{m}-{k}": f.result() for (m, k), f in trials.items()}
    for mode in (1, 2, 3):
        require(results[f"m{mode}-related"]["inventory"] == results[f"m{mode}-reviewed"]["inventory"],
                "relation altered endpoints")
    failures = faults(args.out/"m1-related")
    failures["old_report"] = invoke([*task(args, 3, "related"), "--verify-report",
                                     args.out/"old3/report.json"], 2, "E_STALE")
    path = args.out/"m1-related/report.json"
    altered = load(path)
    altered["endpoint_inventory"]["ports"]["uncertain"]["valid_from"] = "always"
    copy = path.with_name("unsafe.json")
    copy.write_text(json.dumps(altered, sort_keys=True, indent=2)+"\n")
    failures["early_constant"] = invoke([*task(args, 1, "related"), "--verify-report", copy], 2, "E_STALE")
    return dict(compiler=load(path)["tools"]["xumi"], historical=historical, locks=locks,
                trials=results, faults=failures, cold=cold_start(args))


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("compiler", "liberty", "out"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    data = exercise(args)
    (args.out/"results.json").write_text(json.dumps(data, sort_keys=True, indent=2)+"\n")
    if args.compare:
        expected = load(HERE/"results.json")
        expected["compiler"] = data["compiler"]
        require(expected == data, "stage 69 observations changed")
    print("69: two old rejections, 6 new deliveries, 18 corner checks,", len(data["faults"]),
          "faults and two lock mismatches")
    print("candidate", data["compiler"])


if __name__ == "__main__":
    main()
