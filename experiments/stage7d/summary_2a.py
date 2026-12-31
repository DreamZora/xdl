"""Validate the paired builds, inputs and invocation order before comparing P95."""

import argparse
from collections import Counter
from itertools import product
import json
from pathlib import Path
from statistics import median

from ..legacy_release import source as original
from . import interactive, transport
from .cases import SUITES, workloads
from .edits import changes, inventory
from .measure import digest
from .summary import line, read, table


def validate(root):
    builds = None
    rounds = {}
    for name in ("interactive", "interactive-repeat", "transport", "edits-paired"):
        meta = json.loads((root / f"{name}.json").read_text())
        rounds[name] = meta["rounds"]
        pair = meta["baseline"], meta["candidate"]
        if builds is not None and pair != builds:
            raise ValueError(f"{name}: different compiler pair")
        builds = pair
        if meta["csv_sha256"] != digest(root / f"{name}.csv"):
            raise ValueError(f"{name}: data changed")
        if not meta["sources"] or any(digest(original(p)) != h for p, h in meta["sources"].items()):
            raise ValueError(f"{name}: source changed")
    if rounds["interactive"] != 101 or rounds["interactive-repeat"] < 1010:
        raise ValueError("incomplete interactive or repeat run")
    return rounds["edits-paired"]


def edit_table(path, rounds, suite="base"):
    if rounds < 404 or rounds % 4:
        raise ValueError("incomplete paired edits")
    edits = ("unchanged", "comment", "body", "error", "repair")
    frozen = SUITES[suite]
    groups = read(path, ("case", "edit"), product(frozen, edits), rounds, frozen)
    table(["负载", "冷改逻辑", "热改逻辑", "冷诊断", "热诊断", "超限项 / 10"])
    for case in workloads(suite):
        timings = []
        over = 0
        files = {p: original(p.relative_to(Path.cwd())).read_text() for p in case.sources}
        for label, _, _, rebuilt in changes(case, files):
            rows = groups[case.name, label]
            orders = Counter((r["first"], r["first_build"]) for r in rows)
            for key in product(("cold", "warm"), ("baseline", "candidate")):
                if orders[key] != rounds // 4:
                    raise ValueError(f"{case.name} {label}: unbalanced order")
            expected = (("", "", "E_NAME") if rebuilt is None
                        else (str(len(inventory(case))), str(len(rebuilt)), "sv"))
            if any((r["cold_rebuilt"], r["warm_rebuilt"], r["outcome"]) != expected for r in rows):
                raise ValueError(f"{case.name} {label}: changed rebuilds or diagnostic")
            for field in ("cold_ns", "warm_ns"):
                old, new = [[int(r[p + field]) for r in rows] for p in ("baseline_", "")]
                if min(old + new) <= 0:
                    raise ValueError("invalid duration")
                center, a = interactive.percentiles(old)
                _, b = interactive.percentiles(new)
                band = 3 * median(abs(v-center) for v in old) / center
                over += b > a * (1 + max(0.05, band))
                if label in ("body", "error"):
                    timings.append(f"{a/1000:.1f} / {b/1000:.1f}")
        line(case.name, *timings, over)
    return groups


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    root = cli.parse_args().root
    rounds = validate(root)
    print("### 持续交互，首次测量\n")
    interactive.summarize(root / "interactive.csv", source=original)
    print("\n### 持续交互，扩大样本复测\n")
    interactive.summarize(root / "interactive-repeat.csv", source=original)
    print("\n### 完整轨迹传输\n")
    transport.summary(root / "transport.csv")
    print("### 编译会话 P95，旧版与新版对照，单位 µs\n")
    edit_table(root / "edits-paired.csv", rounds)


if __name__ == "__main__":
    main()
