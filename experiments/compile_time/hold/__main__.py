"""Replay the plotter migration and frozen pulse edits with both compilers."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.stage39c import require
from .checks import HERE, evaluate, faults, score, template
from .fixtures import PLOT


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    old = args.baseline.resolve(strict=True)
    new = args.candidate.resolve(strict=True)
    result = dict(template=template(new))
    original = HERE/"plot"/"old.xdl"
    base, reference = evaluate(old, original, PLOT)
    unchanged, same_source = evaluate(new, original, PLOT)
    migrated, same_task = evaluate(new, HERE/"plot"/"new.xdl", PLOT)
    require(reference == same_source == same_task, "plot hardware changed")
    require(base["results"] == unchanged["results"] == migrated["results"], "plot costs changed")
    result["plot"] = dict(baseline=base, old=unchanged, new=migrated)
    with TemporaryDirectory() as tmp:
        result["faults"] = faults(new, Path(tmp))
    result["new"], a = score(new, "new")
    result["old"], b = score(new, "old")
    result["same_pulse_outputs"] = a is not None and a == b
    print(json.dumps(result, indent=2, ensure_ascii=False))
    for arm in ("old", "new"):
        require(result[arm][-1]["passed"], f"{arm} failed")
    require(result["same_pulse_outputs"], "pulse hardware changed")


if __name__ == "__main__":
    main()
