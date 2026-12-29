"""Recompute the environment decision, every metric and overlap with the five old stops."""
import argparse
import json
from pathlib import Path
from unittest.mock import patch

from ..stage74.report import require
from ..stage82delivery import read
from ..stage88delivery import GENERATION
from ..stage88delivery.review import inspect as previous
from ..stage88release import review as original
from ..stage88release.prepare import save
from ..stage88release.recheck import FIRST
from ..stage88release.recheck.review import difference
from . import HERE, KEYS, LIMIT, OLD, admitted, frozen


def dual(runs):
    return {key: runs[key] for key in KEYS}


def decide(groups):
    require(1 <= len(groups) <= LIMIT, "wrong pair count")
    for i, group in enumerate(groups, 1):
        if group["quiet"]:
            require(i == len(groups), "continued after a quiet pair")
            return i
    require(len(groups) == LIMIT, "missing required pair")
    return None


def review(root):
    _, stamp = frozen()
    old = previous(OLD, GENERATION)["stops"]
    require(len(old) == 5 and all("/map/" in name for name in old), "88d result changed")
    rss = read(GENERATION / "series/rss.json.gz")
    rss["runs"] = dual(rss["runs"])
    files = {f.name for f in root.iterdir()} - {"review.json.gz"}
    seen = [read(base / f"{i}.json.gz") for base in (FIRST / "series", OLD) for i in (1, 2)]
    groups = []
    for group in range(1, LIMIT+1):
        if not files:
            break
        pair = []
        for i in (1, 2):
            name = f"{group}-{i}.json.gz"
            require(name in files, "missing or out-of-order window")
            files.remove(name)
            row = read(root / name)
            require(row["group"] == group and all(row[k] == v for k, v in stamp.items()), "wrong inputs")
            require(all(w["preflight"] != row["preflight"] and dual(w["runs"]) != row["runs"]
                        for w in seen), "duplicate preflight or samples")
            seen.append(row)
            pair.append(row)
        quiet = admitted(pair)
        with patch.object(original, "KEYS", KEYS):
            result = original.summarize(pair, rss, stamp["controls"])
        require(quiet == all(w["quiet"] for w in result["windows"]), "environment decision changed")
        stops = {f"{key}/{name}": item["stop"]
                 for key, metrics in result["decisions"].items()
                 for name, item in metrics.items() if item["stop"]}
        groups.append(dict(quiet=quiet, stops=stops, overlap=difference(old, stops), observed=result))
    require(not files, "unexpected samples")
    selected = decide(groups)
    return dict(**stamp, previous=old, groups=groups, selected=selected,
                equivalent=selected is not None and not groups[selected-1]["stops"])


def inspect(root, *, write=False):
    result = review(root)
    path = root / "review.json.gz"
    if write:
        save(path, result)
    require(read(path) == result, "stale report")
    return dict(selected=result["selected"], equivalent=result["equivalent"],
                stops=[v["stops"] for v in result["groups"]])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path, default=HERE / "results", nargs="?")
    cli.add_argument("--save", action="store_true")
    args = cli.parse_args()
    print(json.dumps(inspect(args.root, write=args.save), indent=2))
