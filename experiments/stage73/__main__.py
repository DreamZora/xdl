"""Replay both builds on identical inputs. Preserve the measured first edits separately."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import subprocess
from time import perf_counter_ns

from xumi_tools.coverage import require
from xumi_tools.project.manifest import digest
from . import HERE, TOP
from .audit import replay, sealed
from .editor import check


def paired(baseline, candidate, out):
    builds = {"baseline": baseline, "candidate": candidate}
    report = dict(programs={k: digest(c) for k, c in builds.items()}, editor={}, cases={}, replay_ns={},
                  synthesis=subprocess.check_output(["yosys", "-V"], text=True).strip())
    for label, binary in builds.items():
        report["editor"][label] = check(binary, legacy=label == "baseline")
    comparable = deepcopy(report["editor"]["candidate"])
    for position in comparable["trace"]["coordinates"].values():
        require(position["bound"] != position["logical"], "ambiguous pin locations")
        position["bound"] = None
    require(report["editor"]["baseline"] == comparable, "unrelated editor or RTL change")
    for i, case in enumerate(TOP):
        _, grade = sealed(case)
        require(grade["compiler"] == report["programs"]["baseline"], "wrong baseline")
        times = report["replay_ns"][case] = {}
        # Alternate replay order. Independent edits occurred only once.
        for label in list(builds)[::1 if i % 2 == 0 else -1]:
            start = perf_counter_ns()
            result = replay(builds[label], case, out/label/case)
            times[label] = perf_counter_ns() - start
            old = report["cases"].setdefault(case, result)
            require(result == old, f"paired behavior, diagnostics or costs changed for {case}")
        print(case, "matched", times)
    return report


def stable(report):
    return {key: value for key, value in report.items() if key not in {"programs", "replay_ns"}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True, help="exact 72 preview compiler")
    parser.add_argument("--compiler", type=Path, required=True, help="73 or later candidate")
    parser.add_argument("--out", type=Path, required=True, help="fresh replay directory")
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    args.out.mkdir(parents=True)
    report = paired(args.baseline.resolve(strict=True), args.compiler.resolve(strict=True), args.out)
    (args.out/"results.json").write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")
    if args.compare:
        saved = json.loads((HERE/"results.json").read_text())
        require(stable(report) == stable(saved), "different behavior, costs, tools or source locations")
        print("matched archive", report["programs"])


if __name__ == "__main__":
    main()
