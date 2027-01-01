"""Publish paired deltas without treating a short reply as an optimization."""
from collections import defaultdict
import json
import os
from pathlib import Path
import sys


def compare(report, suite):
    if (report["baseline"], report["candidate"]) != (os.environ["BASE"], os.environ["GITHUB_SHA"]):
        raise ValueError("benchmark revisions differ from the checked-out pair")
    groups = defaultdict(dict)
    for row in report["summary"]:
        if suite == "174-default":
            if row["step"] == "summary":
                continue  # The candidate alone has the compact project receipt.
            key = ("interpreter", "–", row["step"], row["metric"])
        else:
            key = (row["engine"], row["depth"], row["phase"], row["metric"])
        if row["window"] in groups[key]:
            raise ValueError(f"duplicate window: {key}")
        groups[key][row["window"]] = row

    if suite == "174-default":
        compact = [row for row in report["summary"] if row["step"] == "summary" and row["metric"] == "wall"]
        if sorted(row["window"] for row in compact) != [0, 1]:
            raise ValueError("missing compact receipt window")
        medians = ", ".join(f"{row['medians']['b']:.2f} ms" for row in compact)
        yield f"R8 compact receipt: {report['checks']['r8_summary_bytes']} B; candidate medians: {medians}.\n"
        operations = ["project", "review", "first", "hot", "fault", "repair"]
        expected = {("interpreter", "–", phase, "wall") for phase in operations}
    else:
        engines = ["interpreter", "orc"] if suite == "182-static-orc" else ["interpreter"]
        operations = ["cli", "first", "hot", "long", "fault", "repair", "edit"]
        expected = {(engine, 32, phase, "wall") for engine in engines for phase in operations}
        expected.update((engine, 32, "probe", "kernel") for engine in engines)
        if "orc" in engines:
            expected.add(("orc", 1, "edit", "wall"))
    if missing := expected - groups.keys():
        raise ValueError(f"missing paired measurements: {sorted(missing)}")

    yield "| Engine | Depth | Operation | Metric | Window 1 | Window 2 | Review |"
    yield "|---|---:|---|---|---:|---:|---|"
    for key, windows in groups.items():
        if windows.keys() != {0, 1}:
            raise ValueError(f"missing window: {key}")
        readings = []
        for i in (0, 1):
            row = windows[i]
            delta, noise = row["change"], row["noise"]
            readings.append((delta, noise))
        available = all(d is not None and n is not None for d, n in readings)
        if not available:
            status = "no ratio"
        elif all(d > max(.05, n) for d, n in readings):
            status = "investigate"
            print("::warning::Both windows exceed 5% and baseline variation:", *key)
        else:
            status = ""
        if status or key in expected or key[-1] in {"launch_to_reply", "start_to_reply"}:
            values = [f"{d:+.1%} ({n:.1%})" if d is not None and n is not None else "–"
                      for d, n in readings]
            yield "| " + " | ".join(map(str, (*key, *values, status))) + " |"


def main():
    report = json.loads(Path(sys.argv[1]).read_text())
    suite = os.environ["SUITE"]
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as log:
        print(f"## Paired replay: {suite}", file=log)
        print("Median paired change (baseline variation). Positive = slower or more memory.\n", file=log)
        for line in compare(report, suite):
            print(line, file=log)


if __name__ == "__main__":
    main()
