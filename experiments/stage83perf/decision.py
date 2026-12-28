"""Decide the two independent series without selecting individual rounds."""
import argparse
from pathlib import Path

from ..stage82delivery import read
from . import HERE, require
from .report import collect


def decision(main, focus):
    for key in ("binaries", "rust", "source"):
        require(main[key] == focus[key], "different builds")
    require(set(main["results"]) == {"r6c", "n4b"} and set(focus["results"]) == {"n4b"},
            "wrong workloads")
    for name, group, metric in main["stop"]:
        require(name == "n4b" and metric == "wall"
                and not main["results"][name][group][metric]["repeated_tail"],
                "unresolved initial failure")
    require(not focus["stop"], "focused repeat inconclusive")
    return dict(binaries=main["binaries"], initial_stop=main["stop"],
                quiet=main["quiet"] and focus["quiet"])


def verify(directory):
    pair = []
    for label in ("primary", "focus"):
        summary = collect(directory/label, n4b_only=label == "focus")
        require(summary == read(directory/label/"summary.json"), "stale measurement summary")
        pair.append(summary)
    return decision(*pair)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("directory", type=Path, nargs="?", default=HERE)
    print(verify(cli.parse_args().directory))
