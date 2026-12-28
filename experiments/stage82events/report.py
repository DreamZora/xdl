"""Offline checks and a conservative two-window verdict."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage74 import digest
from ..stage74.report import require
from ..stage79a import ORDERS
from ..stage79events import read
from ..stage79events.report import exclude, paired
from . import BASE, HERE
from .inputs import LENGTHS, prepare

PRIMARY = ("kernel", "thread")
PHASES = ("read", "build", "plan", "decode", "init", *PRIMARY, "validate", "rss", "wall", "cpu_ns")
GUARDS = (*PRIMARY, "rss")


def programs(builds):
    a, b = builds["A"], builds["B"]
    require(a["rev"] == BASE and b["rev"] != BASE and a["binary"] != b["binary"], "wrong builds")
    require(all(a[k] == b[k] for k in ("toolchain", "args", "flags")), "different toolchains")
    require(a["args"] == ["cargo", "build", "--release", "--locked", "--example", "stage82", "-j", "4"],
            "different flags")
    require(a["sources"]["examples/stage82.rs"] == digest(HERE/"stage82.rs"), "changed harness")
    changed = sorted(k for k in a["sources"].keys() | b["sources"].keys()
                     if a["sources"].get(k) != b["sources"].get(k))
    require(changed and all(k == "src/sim.rs" or k.startswith("src/sim/") for k in changed),
            f"unexpected change {changed}")
    return changed


def validate(row, case, cpu):
    require(cpu is None or row["cpu"] == cpu, "different CPU")
    require(sorted(row["outputs"]) == case["outputs"] and row["events"] == case["events"]
            and row["checked"] == case["events"] * len(case["outputs"]), "incomplete output")
    require(all(type(row[k]) is int and row[k] > 0 for k in PHASES), "invalid timing")
    require(0 <= row["wait"] <= row["wall"] and row["kernel"] <= row["wall"]
            and row["thread"] <= row["cpu_ns"] + 2000, "broken timing boundary")


def summarize(row):
    exclude_reasons = exclude(row)
    changed = programs(row["builds"])
    require(row["runs"].keys() == row["faults"].keys() == row["cases"].keys() == LENGTHS.keys(),
            "incomplete workload")
    result = {}
    for name, case in row["cases"].items():
        require(row["faults"][name] == dict(A=case["fault"], B=case["fault"]), "wrong first error")
        runs = row["runs"][name]
        require([r["order"] for r in runs] == ORDERS, "missing or misordered trial")
        for trial in runs:
            require(set(trial["values"]) == set("ABR"), "missing program")
            for sample in trial["values"].values():
                validate(sample, case, row["cpu"])
        result[name] = {}
        for phase in PHASES:
            data = [{k: v[phase] for k, v in r["values"].items()} for r in runs]
            result[name][phase] = paired(data, not exclude_reasons)
    return dict(excluded=exclude_reasons, changed=changed, cpu=row["cpu"], stats=result)


def verdict(windows, name):
    if len(windows) != 2 or any(w["excluded"] for w in windows):
        return "uncertain"
    stages = [w["stats"][name] for w in windows]
    if any(all(s[k]["direction"] == "slower" for s in stages) for k in PRIMARY):
        return "slower"
    if any(all(all(s[k]["tail_review"].values()) for s in stages) for k in GUARDS):
        return "tail-risk"
    if all(s[k]["direction"] == "faster" for s in stages for k in PRIMARY) and not any(
            any(s[k]["tail_review"].values()) for s in stages for k in GUARDS):
        return "faster"
    return "uncertain"


def report(folder):
    raw = [read(folder/f"{i}.json.gz") for i in (1, 2)]
    require(raw[0]["builds"] == raw[1]["builds"], "different binaries")
    with TemporaryDirectory() as tmp:
        require(raw[0]["cases"] == raw[1]["cases"] == prepare(Path(tmp)), "changed fixture")
    windows = [summarize(r) for r in raw]
    if raw[0]["policy"] != raw[1]["policy"]:
        for window in windows:
            window["excluded"].append("different-window-policy")
            for phases in window["stats"].values():
                for stats in phases.values():
                    stats["direction"] = "uncertain"
    return dict(windows=windows, verdict={name: verdict(windows, name) for name in LENGTHS})


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("directory", type=Path, nargs="?", default=HERE)
    args = cli.parse_args()
    print(json.dumps(report(args.directory), indent=2, sort_keys=True))
