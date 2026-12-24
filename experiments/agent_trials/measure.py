"""Pair two RTL replays of the same saved answers. Does not query a model."""

import json
from statistics import median

from .__main__ import grade
from .cases import HERE, TASKS


def run():
    observations = {}
    for task in TASKS:
        first = (HERE / "answers" / f"{task}.1.xdl").read_text()
        # These deliberate errors are controls only. Never count them as submissions.
        if task == "generate":
            needle = "sticky | (enable & carry)"
            if first.count(needle) != 1:
                raise RuntimeError("unexpected accumulator answer")
            negative = first.replace(needle, "enable & carry")
        else:
            negative = (HERE / f"{task}.txt").read_text().split("\n", 2)[2]

        results = {}
        for target in ("sv", "v"):
            bad = grade(task, negative, target)
            expected = "compile" if task == "diagnostic" else "behavior"
            if bad["status"] != expected:
                raise RuntimeError(f"{task}/{target} expected {expected}, got {bad}")
            results[target] = {"control": bad, "samples_ms": []}
        for index in range(6):
            for target in (("sv", "v") if index % 2 == 0 else ("v", "sv")):
                good = grade(task, first, target)
                if good["status"] != "passed":
                    raise RuntimeError(f"{task}/{target} replay {index + 1} failed: {good}")
                results[target]["samples_ms"].append(good["tool_ms"])
        for row in results.values():
            row["median_ms"] = round(median(row["samples_ms"]), 3)
        observations[task] = results
    return observations


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
