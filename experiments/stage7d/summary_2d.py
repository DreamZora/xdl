"""Check the 7d.2d comparisons, plan reuse, profile components and recheck."""

import argparse
import json
from pathlib import Path
from statistics import median

from ..legacy_release import source as original
from . import paired, plans, reuse, summary_2a
from .cases import SUITES, workloads
from .profile import DISPATCH_PARTS
from .sampling import BUILDS, CASES, PARTS, expected_arithmetic
from .summary import line, read, table

# Each edge names the baseline and candidate revisions in the reproduction recipe.
PAIRS = {"compact": ("old", "compact"), "compiled": ("compact", "compiled"),
         "cache": ("compiled", "nested"), "dispatch": ("nested", "new"),
         "retained": ("compiled", "new"), "overall": ("old", "new"),
         "layout-default": ("compiled", "new"),
         "layout-compiled": ("compiled", "sorted-compiled"),
         "layout-new": ("new", "sorted-new"),
         "layout-paired": ("sorted-compiled", "sorted-new")}


def load(path):
    return json.loads(path.with_suffix(".json").read_text())


def intervals(row, clocked, size):
    n = int(row["samples"])
    total = int(row["instrumented_ns"])
    settle, observe, commit, dispatch = (int(row[k]) for k in PARTS)
    validate, drive = (int(row[k]) for k in DISPATCH_PARTS)
    parts = (settle, observe, commit, validate, drive, dispatch-validate-drive)
    if (int(row["encoded_bytes"]) != size or int(row["kernel_ns"]) <= 0
            or int(row["settles"]) != (2*n-1 if clocked else n)
            or total <= 0 or sum(parts) != total or min(parts) < 0):
        raise ValueError("invalid profile timing, observation size or settle count")
    return [100*x/total for x in parts]


def profile(root, probes, compiler):
    table(["负载", "求值", "观察", "提交", "校验", "驱动", "其余"])
    instrumented = None
    for suite, cases in SUITES.items():
        path = root / "profile" / f"{suite}.csv"
        meta = load(path)
        if instrumented is None:
            instrumented = meta["instrumented"]
        if (meta.get("suite", "base") != suite or meta["capture"] != "slots"
                or meta["compiler"] != compiler or meta["ordinary"] != probes["candidate"]
                or meta["instrumented"] != instrumented or instrumented == meta["ordinary"]
                or meta["arithmetic"] != {name: expected_arithmetic(name) for name in cases}):
            raise ValueError(f"{suite}: inconsistent profile probes")
        profiles = read(path, ("case",), [(c,) for c in cases], 7, cases)
        for case in workloads(suite):
            rows = profiles[case.name,]
            ratios = [intervals(row, "rst" in case.inputs, probes["encoded_bytes"][case.name])
                      for row in rows]
            line(case.name, *(f"{median(field):.1f}%" for field in zip(*ratios)))


def check_shapes(results, reused):
    for case in CASES:
        def shape(name, build):
            row = results[name][case, build][0]
            return row["nodes"], row["slots"], row["instructions"]

        shared = reused[case,][0]
        final = shape("overall", "candidate")
        if (shape("compact", "candidate") != shape("compiled", "baseline")
                or shape("compiled", "candidate") != final
                or any(shape(name, side) != final for name in PAIRS
                       if name not in ("compact", "compiled", "overall") for side in BUILDS)
                or (shared["nodes"], shared["slots"], shared["instructions"]) != final):
            raise ValueError(f"{case}: inconsistent execution plans")


def check_probes(pairs, shared):
    identities = {"new": shared["probe"]}
    for name, versions in PAIRS.items():
        meta = pairs[name]
        for side, version in zip(BUILDS, versions):
            if (identities.setdefault(version, meta[side]) != meta[side]
                    or meta["encoded_bytes"] != shared["encoded_bytes"]):
                raise ValueError(f"{name}: inconsistent {version} probe or encoded sizes")


def summary(root):
    pairs = {name: load(root / name) for name in PAIRS}
    check_probes(pairs, load(root / "reuse"))
    overall = pairs["overall"]
    results = {}
    for name in PAIRS:
        print(f"\n### {name}\n")
        results[name] = plans.summary(root / f"{name}.csv", source=original)
    print("\n### 共享特化\n")
    check_shapes(results, reuse.summary(root / "reuse.csv", source=original))
    summary_2a.validate(root)
    print("\n### 插桩分项占比\n")
    profile(root, overall, load(root / "transport")["candidate"])
    print("\n### 原六组复测\n")
    paired.summary(root / "profile/paired.csv", overall)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    summary(cli.parse_args().root)
