"""Rebuild both versions' observations and show every original or new regression."""
import argparse
from pathlib import Path

from ..release_perf import PINNED, verify_engines
from ..release_perf.report import replay
from ..stage72 import encode, require
from ..stage74 import digest
from ..stage83legacy import read
from . import ORIGINAL_SHA, SEVEN, VERSION, comparisons, identities, original


def result(data, ids):
    # This verifies the controls, order, non-overlapping windows, load, input,
    # successful responses, first mismatch and recovery before comparing times.
    report = replay(data, ids, 0)
    points = comparisons(data["samples"])
    require(report["requests"] == 21420 and report["observations"] == 88381368
            and len(points) == 70, "unexpected coverage")
    risks = report["p95_or_peak"]
    p95 = [k for k, v in points.items() if v["p95_risk"]]
    peaks = [k for k, v in points.items() if v["peak_risk"]]
    require(set(p95) == {".".join(x[:3]) for x in risks if x[3] == "tail"}
            and set(peaks) == {".".join(x[:3]) for x in risks if x[3] == "peak"}, "inconsistent risks")
    return dict(programs=ids, processes=len(data["samples"]), requests=report["requests"],
                observations=report["observations"], intervals=data["intervals"], points=points,
                kernel=data["kernel"], python=data["python"], environment=report["environment"],
                p95=p95, peaks=peaks, long_slower=report["slower"], repeated=report["repeated"],
                long_not_faster=report["not_faster"], no_tail_or_peak_risk=not risks,
                no_detected_regression=not risks and not report["slower"],
                all_long_faster_without_risk=not risks and not report["not_faster"])


def released():
    previous = result(original(), PINNED)
    require(set(previous["p95"]) == set(SEVEN) and not previous["peaks"], "changed release decision")
    return previous


def compare(previous, current):
    def pair(key):
        return {"1.0.0": previous["points"][key]["wall_p95_ns"],
                VERSION: current["points"][key]["wall_p95_ns"]}

    return dict(seven={k: pair(k) for k in SEVEN},
                recurring=[k for k in SEVEN if k in current["p95"]],
                new=[k for k in current["p95"] if k not in SEVEN],
                no_longer_exceeded=[k for k in SEVEN if k not in current["p95"]],
                previous_long_slower=previous["long_slower"])


def review(root, compiler, llvm):
    ids = identities(compiler, llvm)
    files = {name: digest(root / name) for name in ("controls.json.gz", "mixed.json.gz")}
    require(read(root / "manifest.json") == dict(programs=ids, version=VERSION, files=files),
            "wrong revision or replaced samples")
    control = read(root / "controls.json.gz")
    require(control["programs"] == ids and verify_engines(control["engines"]) == 229,
            "unexpected engine controls")
    previous = released()
    current = result(read(root / "mixed.json.gz"), ids)
    return dict(version=VERSION, files=files, original=ORIGINAL_SHA, controls=229,
                comparison=compare(previous, current), current=current)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    group = cli.add_mutually_exclusive_group(required=True)
    group.add_argument("--released", action="store_true", help="audit the published 1.0.0 samples only")
    group.add_argument("--run", type=Path, help="directory with a complete 1.0.1 measurement")
    cli.add_argument("--sha256")
    cli.add_argument("--orc-sha256")
    options = cli.parse_args()
    if options.released:
        if options.sha256 or options.orc_sha256:
            cli.error("--released takes no candidate hashes")
        report = released()
    else:
        if not (options.sha256 and options.orc_sha256):
            cli.error("supply --sha256 and --orc-sha256 from an independent build record")
        report = review(options.run, options.sha256, options.orc_sha256)
    print(encode(report).decode(), end="")


if __name__ == "__main__":
    main()
