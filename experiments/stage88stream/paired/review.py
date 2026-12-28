"""Run the original stage 83 review and apply the additional stage 88a limits."""
import argparse
import json
from pathlib import Path
from unittest.mock import patch

from ...stage74.report import require
from ...stage82delivery import read
from ...stage83perf import report
from .. import PROGRAMS, SOURCES
from . import HERE


def evaluate(folder):
    with patch.object(report, "BASE", PROGRAMS["A"]):
        data = report.collect(folder)
    require(data["binaries"] == list(PROGRAMS.values()) and data["source"] == SOURCES["B"]
            and data["rust"].startswith("rustc 1.99.0 "), "wrong trial")
    return data


def signals(summary):
    # Include noise or median risks even on metrics originally required
    # to show a speedup. Preserve all original stops separately.
    risks, tails = [], []
    for name, groups in summary["results"].items():
        for group, item in groups.items():
            peaks = item["peak_kib"]
            if item["peak_risk"]:
                risks.append([name, group, "rss"])
            if (name, group) == ("r6c", "verify") and 5 * peaks["B"] > 4 * min(peaks["A"], peaks["R"]):
                risks.append([name, group, "memory target"])
            for metric in ("wall", "cpu_ns"):
                observations = [w["results"][name][group][metric] for w in summary["windows"]]
                signal = [i for i, v in enumerate(observations, 1) if v["tail"]]
                if signal:
                    tails.append([name, group, metric, signal])
                if len(signal) == 2 or any(v["ratio"] > max(1.05, v["noise"]) or v["noise"] > 1.10
                                           for v in observations):
                    risks.append([name, group, metric])
    return dict(quiet=summary["quiet"], stop=summary["stop"], risks=risks, tails=tails)


def check(folder, *, save=False):
    data = evaluate(folder)
    path = folder / "summary.json"
    if save:
        with path.open("x") as stream:
            json.dump(data, stream, indent=2, sort_keys=True)
            stream.write("\n")
    require(data == read(path), "stale summary")
    return signals(data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", nargs="?", type=Path, default=HERE / "results")
    parser.add_argument("--save", action="store_true")
    args = parser.parse_args()
    print(json.dumps(check(args.folder, save=args.save), indent=2))
