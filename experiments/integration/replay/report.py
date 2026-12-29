"""Reproduce the 87f decisions separately, then check startup-inclusive tails."""
import argparse
from itertools import product
from pathlib import Path

from ...stage72 import encode, require
from ...stage74 import digest
from ...stage83legacy import read
from ...stage87decode.report import distribution
from ...stage87follow import HERE as PRIOR
from ...stage87mixed.__main__ import CASES, LABELS, TOOLS
from ...stage87mixed.report import audit, guard
from ...stage87paired import controls
from ..build import COMMIT, PRODUCTION
from . import CPUS, MODES, archive, paired, receipt

REFERENCE = "188bea9bd31c9b016699826738575ee20d1cbfe55d4062f2986cb97fc376ec59"
START = ("launch", "barrier", "write", "to_first", "to_reply")


def identities(production=False):
    path = receipt(production)
    require(digest(path) == (archive(production) / "build.sha256").read_text().strip(), "build receipt")
    record = read(path)
    require(record["commit"] == (PRODUCTION if production else COMMIT), "candidate source revision")
    programs = record["programs"]
    require(programs["A"] == TOOLS["base"] == TOOLS["repeat"] and
            len(programs["B"]) == 64 and programs["B"] not in TOOLS.values(), "build programs")
    if production:
        require(programs["B"] != identities()["fast"], "expected revised program")
    return dict(TOOLS, fast=programs["B"])


def review_controls(data, production=False):
    result = controls.review(data, expected_tools=identities(production))
    require(data["missing"] == read(PRIOR / "controls.json.gz")["missing"], "binding diagnostics")
    return result


def order(data):
    for row, (cpu, i, case, label, mode) in zip(data["samples"], paired(), strict=True):
        require((row["cpu"], row["round"], row["case"], row["label"], row["mode"])
                == (cpu, i, case, label, mode), "changed interleaving")
        timing = row["timings"]["source"]
        start = row["startup"]
        require(start.keys() == {*START, "stdin_ready"} and
                all(type(start[k]) is int and start[k] >= 0 for k in START) and
                start["stdin_ready"] is (mode == "ready") and start["launch"] > 0 and
                start["barrier"] >= int(mode == "ready") and
                start["write"] >= start["launch"] + start["barrier"] and
                start["to_first"] == start["write"] + timing["first"] and
                start["to_reply"] == start["write"] + timing["wall"], "invalid startup")


def startup(rows):
    groups, risks = {}, []
    for cpu, name in product(CPUS, CASES):
        cohort = [r for r in rows if r["cpu"] == cpu and r["case"] == name]
        points = groups[f"{cpu}.{name}"] = {}
        for k in (*START, "first", "wall", "cpu", "wait"):
            series = {label: [r["startup"][k] if k in START else r["timings"]["source"][k]
                              for r in cohort if r["label"] == label] for label in LABELS}
            by_label = {label: distribution(values) for label, values in series.items()}
            points[k] = dict(ns=by_label)
            if k in ("to_first", "to_reply"):
                points[k].update(guard({label: v["p95"] for label, v in by_label.items()}))
                if points[k]["risk"]:
                    risks.append([str(cpu), name, k])
    return dict(groups=groups, risks=risks)


def report(folder=None, production=False):
    folder = folder or archive(production)
    path = folder / "controls.json.gz"
    controls_result = review_controls(read(path), production)
    raw = folder / "samples.json.gz"
    data = read(raw)
    gate = data["gate"]
    require(gate["controls"] == digest(path) and gate["build"] == digest(receipt(production))
            and gate["reference"] == REFERENCE == digest(PRIOR / "samples.json.gz")
            and 0 <= gate["load1"] < 12 and 0 < gate["time_ns"] < data["intervals"]["10"]["start_ns"],
            "preconditions")
    prior = read(PRIOR / "samples.json.gz")
    for key in ("controls", "inputs", "timed"):
        require(data[key] == prior[key], "changed " + key)
    order(data)
    require(data["loads"].keys() == set(MODES), "wrong arms")
    arms = {}
    for mode in MODES:
        rows = [r for r in data["samples"] if r["mode"] == mode]
        arm = audit(dict(data, samples=rows, loads=data["loads"][mode]), expected_tools=identities(production))
        arm["startup"] = startup(rows)
        arms[mode] = arm
    passed = not controls_result["risks"] and all(
        arm["decision"]["trial_pass"] and not arm["startup"]["risks"] for arm in arms.values())
    return dict(passed=passed, arms=arms, bindings=controls_result, sample_sha256=digest(raw))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path, nargs="?")
    cli.add_argument("--production", action="store_true")
    cli.add_argument("--controls", action="store_true")
    args = cli.parse_args()
    folder = args.folder or archive(args.production)
    result = (review_controls(read(folder / "controls.json.gz"), args.production)
              if args.controls else report(folder, args.production))
    print(encode(result).decode(), end="")
