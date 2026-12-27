"""Interleave equal-output and changed-output pairs in otherwise identical processes."""
import argparse
import csv
import json
import os
from pathlib import Path
from statistics import median

from . import DEPTHS, HERE, ROUNDS, digest, require
from .__main__ import command, prepare


def report(rows):
    require(len(rows) == ROUNDS*len(DEPTHS)*2, "incomplete control")
    for depth in DEPTHS:
        for mode in ("native", "manual"):
            subset = [r for r in rows if r["depth"] == depth and r["mode"] == mode]
            require([r["round"] for r in subset] == list(range(ROUNDS)), "bad pairing")
            require(all(r["first"] == ("default" if i % 2 == 0 else "word")
                        for i, r in enumerate(subset)), "unbalanced order")
            require(all((r["default_sha"] == r["word_sha"]) == (mode == "manual") for r in subset),
                    "unexpected emission change")
            for field in ("build", "emit", "replay"):
                delta = [int(r["word_"+field])-int(r["default_"+field]) for r in subset]
                yield depth, mode, field, median(delta)/1000, sum(t > 0 for t in delta)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--default", type=Path, required=True)
    parser.add_argument("--word", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    meta = json.loads((HERE/"report.json").read_bytes())
    require(len(os.sched_getaffinity(0)) == 1, "pin one CPU")
    probes = {k: getattr(args, k).resolve()/"examples/forward_cost" for k in ("default", "word")}
    for k, path in probes.items():
        if digest(path) != meta["hashes"][k+"/examples/forward_cost"]:
            print("different build", k, digest(path))
    args.out.mkdir(parents=True, exist_ok=False)
    for depth in DEPTHS:
        for mode in ("native", "manual"):
            work = args.out/f"{depth}-{mode}"
            work.mkdir()
            prepare(work, depth, manual=mode == "manual")
    rows = []
    for i in range(-1, ROUNDS):
        for depth in DEPTHS:
            for mode in (("native", "manual") if i % 4 < 2 else ("manual", "native")):
                row = dict(round=i, depth=depth, mode=mode)
                for key in list(probes)[::1 if i % 2 == 0 else -1]:
                    row.setdefault("first", key)
                    record = json.loads(command(args.out/f"{depth}-{mode}", probes[key], "rtlil")[0])
                    require(record["word_forward"] == (key == "word") and not record["sv_forward"]
                            and not record["profile"] and not record["debug"], "unexpected probe")
                    if mode == "native":
                        variant = "default_il" if key == "default" else "forward_il"
                        require(record["sha256"] == meta["cases"][f"{depth}/{variant}"]["sha256"],
                                "changed native output")
                    row[key+"_sha"] = record["sha256"]
                    for name in ("build", "emit", "replay"):
                        row[key+"_"+name] = record["ns"][name]
                if i >= 0:
                    rows.append(row)
    for line in report(rows):
        print(*line)
    with (args.out/"control.csv").open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
