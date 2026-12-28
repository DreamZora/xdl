"""Review eligibility before inspecting trial timings."""
import argparse
import json
from pathlib import Path

from ..stage78perf import choose, occupied
from ..stage79events import read
from ..stage79events.report import exclude


def screen(raw):
    windows = []
    for row in raw:
        excluded = exclude(row)
        if raw[0]["policy"] != raw[1]["policy"]:
            excluded.append("different-window-policy")
        prior = [s for w in row["preflight"]["windows"] for s in w["samples"]]
        live = row["samples"]
        worst = max((occupied(v) if v["total"] else 1. for s in live
                     for v in s.get("siblings", {}).values()), default=0.)
        tools = sorted({key for sample in prior+live for key in sample["processes"]})
        def limits(samples):
            values = [s["load1"] for s in samples]
            return [min(values), max(values)]
        selection = choose(row["preflight"])
        windows.append(dict(excluded=excluded, group=selection["best_group"], tools=tools,
                            pre_load=limits(prior), live_load=limits(live),
                            pre_busy=selection["worst_busy"], sibling_busy=worst))
    return dict(windows=windows, eligible=len(windows) == 2 and not any(w["excluded"] for w in windows))


def inspect(folder):
    return screen([read(folder/f"{i}.json.gz") for i in (1, 2)])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("directory", type=Path)
    args = cli.parse_args()
    print(json.dumps(inspect(args.directory), indent=2, sort_keys=True))
