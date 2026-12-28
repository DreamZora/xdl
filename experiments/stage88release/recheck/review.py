"""Recompute both decisions, preserving denials, conflicting outcomes and single-window signals."""
import argparse
import json
from pathlib import Path

from ...stage74.report import require
from ...stage82delivery import read
from ..prepare import save
from ..review import summarize, window
from . import FIRST, HERE, HISTORY, PEAK, TOKEN, admission, baseline


def difference(earlier, current):
    old, new = set(earlier), set(current)
    shared = sorted(old & new)
    same = {k: sorted(set(earlier[k]) & set(current[k])) for k in shared}
    return dict(shared=shared, first_only=sorted(old-new), repeat_only=sorted(new-old),
                shared_reasons={k: v for k, v in same.items() if v})


def review(root):
    _, original = baseline()
    rows = []
    result = dict(first=HISTORY, controls=TOKEN, earlier_peak=PEAK, gates=[])
    files = {path.name for path in root.iterdir()} - {"review.json.gz"}
    for number in (1, 2):
        name = f"gate{number}.json.gz"
        item = read(root / name)
        files.remove(name)
        gate = admission(item["preflight"])
        require(item["number"] == number and item["controls"] == TOKEN and item["gate"] == gate,
                "invalid admission decision")
        result["gates"].append(gate)
        if not gate["admitted"]:
            require(not files, "continued after denial")
            return dict(result, denied=number, incomplete=[window(w, i) for i, w in enumerate(rows)])
        name = f"{number}.json.gz"
        row = read(root / name)
        files.remove(name)
        require(item["preflight"] == row["preflight"] and row["controls"] == TOKEN, "different window")
        require(all(row["preflight"] != read(FIRST / f"series/{i}.json.gz")["preflight"]
                    for i in (1, 2)), "reused first series")
        rows.append(row)
    require(not files, "extra measurements")
    repeat = summarize(rows, read(FIRST / "series/rss.json.gz"), TOKEN)
    current = {f"{key}/{metric}": values["stop"]
               for key, groups in repeat["decisions"].items()
               for metric, values in groups.items() if values["stop"]}
    return dict(result, repeat=repeat, stops=current, **difference(original, current))


def inspect(root, *, write=False):
    report = review(root)
    path = root / "review.json.gz"
    if write:
        save(path, report)
    require(read(path) == report, "stale review")
    return {k: v for k, v in report.items() if k not in ("repeat", "incomplete")}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path, default=HERE / "results", nargs="?")
    cli.add_argument("--save", action="store_true")
    opts = cli.parse_args()
    print(json.dumps(inspect(opts.root, write=opts.save), indent=2))
