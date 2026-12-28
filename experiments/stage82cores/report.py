"""Verify both child scheduling evidence and the original unmodified timing criteria."""
import argparse
import json
from pathlib import Path

from ..stage78perf import choose
from ..stage82delivery import PHASES, decide, read, require
from ..stage82delivery.memory import summary
from ..stage82delivery.report import pack
from . import HERE, LIMIT


def verify(row):
    start = row["start"]
    require(row["core_scheduling"] is True and not start["processes"]
            and not start["unreadable"] and start["load1"] < 4, "not an isolated run")
    if "runs" not in row:
        return None
    siblings = choose(row["preflight"])["best_group"]
    require(row["monitor"] == [min(set(row["preflight"]["available"])-set(siblings))],
            "monitor shared the measured core")
    totals = {}
    for name, formats in PHASES.items():
        totals[name] = {}
        for label in "ABR":
            samples = [phase for trial in row["runs"][name]
                       for phase in trial["values"][label].values()]
            require(len(samples) == 12*(len(formats)+1), "incomplete measurements")
            require(all(s["private_core"] is True and s["affinity"] == [row["cpu"]]
                        and s["cpu"] == row["cpu"] for s in samples), "escaped isolation")
            wall = sum(s["wall"] for s in samples)
            wait = sum(s["wait"] for s in samples)
            totals[name][label] = dict(children=len(samples), wait_ns=wait, wall_ns=wall,
                                       wait_percent=100*wait/wall)
    return dict(core=siblings, monitor=row["monitor"], totals=totals)


def collect(folder):
    dirs = sorted(p for p in folder.glob("run*") if p.is_dir())
    require(0 < len(dirs) <= LIMIT and dirs == [folder/f"run{i+1}" for i in range(len(dirs))],
            "missing or extra attempts")
    groups = []
    for path in dirs:
        require(sorted(p.name for p in path.iterdir()) == ["1.json.gz", "2.json.gz"], "missing window")
        groups.append([read(path/f"{i}.json.gz") for i in (1, 2)])
    isolated = [[verify(w) for w in pair] for pair in groups]
    result = decide(groups, limit=LIMIT)
    return dict(**result, scheduling=isolated, memory=summary(read(folder/"rss.json")))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", nargs="?", type=Path, default=HERE)
    cli.add_argument("--pack", type=Path)
    args = cli.parse_args()
    if args.pack:
        pack(args.pack, args.folder)
    print(json.dumps(collect(args.folder), indent=2, sort_keys=True))
