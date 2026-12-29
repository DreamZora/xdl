"""Replay the 88d preflights and all 30 decisions, retaining the separate 88c results."""
import argparse
import json
from pathlib import Path

from ..stage74.report import require
from ..stage82delivery import read
from ..stage88release.prepare import save
from ..stage88release.recheck import FIRST, HERE as RECHECK, HISTORY, baseline
from ..stage88release.recheck.review import difference, inspect as recheck
from ..stage88release.review import summarize
from . import GENERATION, HERE, LIMIT, inputs, selection


def audit(root, stamp):
    files = {p.name for p in root.iterdir()} - {"review.json.gz"}
    windows, preflights = [], []
    old = [read(FIRST / f"series/{i}.json.gz") for i in (1, 2)]
    seen = [w["preflight"] for w in old]
    for i in (1, 2):
        probes = []
        for j in range(1, LIMIT+1):
            name = f"probe-{i}-{j}.json.gz"
            if name not in files:
                break
            files.remove(name)
            env = read(root / name)
            require(env not in seen, "repeated preflight")
            probes.append(env)
            seen.append(env)
        preflights.append(selection(probes, i-1))
        name = f"{i}.json.gz"
        require(name in files, "missing timed window")
        files.remove(name)
        row = read(root / name)
        require(row["preflight"] == probes[-1], "window started on a different survey")
        require(all(row[k] == v for k, v in stamp.items()), "wrong program, controls or peak series")
        require(all(row["runs"] != w["runs"] for w in old + windows), "reused timings")
        windows.append(row)
    require(not files, "extra or incomplete samples")
    return windows, preflights


def review(root, source):
    original, previous = baseline()
    prior = recheck(RECHECK / "results")
    require(prior["denied"] == 1, "changed 88c preflight")
    _, stamp, generation_stops = inputs(source, original)
    pair, preflights = audit(root, stamp)
    observed = summarize(pair, read(source / "series/rss.json.gz"), stamp["controls"])
    quiet = all(w["quiet"] for w in observed["windows"])
    stops = {f"{key}/{name}": v["stop"] for key, series in observed["decisions"].items()
             for name, v in series.items() if v["stop"]}
    return dict(**stamp, history=HISTORY, history_stops=previous, prior_recheck=prior,
                overlap=difference(previous, stops), preflights=preflights, quiet=quiet,
                stops=stops, generation_stops=generation_stops,
                timing_eligible=quiet and not stops and not generation_stops, observed=observed)


def inspect(root, source, *, write=False):
    report = review(root, source)
    target = root / "review.json.gz"
    if write:
        save(target, report)
    require(read(target) == report, "stale review")
    return {k: report[k] for k in ("programs", "preflights", "quiet", "stops", "generation_stops",
                                   "timing_eligible")}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path, default=HERE / "results", nargs="?")
    cli.add_argument("--source", type=Path, default=GENERATION)
    cli.add_argument("--save", action="store_true")
    opts = cli.parse_args()
    print(json.dumps(inspect(opts.root, opts.source, write=opts.save), indent=2))
