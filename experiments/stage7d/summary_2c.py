"""Reconcile the 7d.2c arithmetic probes, paired kernel recheck and CLI builds."""

import argparse
import json
from pathlib import Path
from statistics import median

from . import sampling, summary_2a
from .cases import FROZEN
from .measure import digest
from .summary import line, ms, read, spread, table


def recheck(root):
    run = root / "recheck"
    probes = json.loads((root / "sampling.json").read_text())
    profile = json.loads((run / "profile.json").read_text())
    edits = json.loads((root / "edits-paired.json").read_text())
    repeat = json.loads((run / "edits-paired.json").read_text())
    if (probes.get("arithmetic") is not True or profile["capture"] != "slots"
            or profile["ordinary"] != probes["candidate"]
            or profile["instrumented"] != probes["candidate_profile"]
            or profile["compiler"] != edits["candidate"]
            or repeat["csv_sha256"] != digest(run / "edits-paired.csv")
            or any(repeat[k] != edits[k] for k in ("baseline", "candidate", "sources", "rounds"))):
        raise ValueError("inconsistent recheck identity or data")
    keys = [(c,) for c in FROZEN]
    pairs = read(run / "paired.csv", ("case",), keys, 10, FROZEN)
    profiles = read(run / "profile.csv", ("case",), keys, 7, FROZEN)
    table(["负载", "旧内核 ms / 波动带", "新内核 ms / 波动带", "配对变化", "新版更快的对数"])
    for i, case in enumerate(FROZEN):
        if profile["arithmetic"][case] != sampling.expected_arithmetic(case):
            raise ValueError(f"{case}: inconsistent arithmetic")
        for row in profiles[case,]:
            if (int(row["encoded_bytes"]) != probes["encoded_bytes"][case]
                    or int(row["kernel_ns"]) <= 0 or int(row["settle_ns"]) <= 0
                    or sum(int(row[k]) for k in sampling.PARTS) != int(row["instrumented_ns"])):
                raise ValueError(f"{case}: inconsistent profile")
        rows = pairs[case,]
        ratios = []
        for row in rows:
            a, b = int(row["baseline_ns"]), int(row["candidate_ns"])
            if (min(a, b) <= 0 or row["first"] != sampling.BUILDS[(i+int(row["round"])-1) % 2]
                    or any(row[k+"_sha256"] != probes[k] for k in sampling.BUILDS)):
                raise ValueError(f"{case}: inconsistent ordinary probes or order")
            ratios.append(b/a)
        times = []
        for build in sampling.BUILDS:
            field = build+"_ns"
            times.append(f"{ms(rows, field):.3f} / {spread(rows, field)[1]:.1f}%")
        line(case, *times, f"{median(ratios)-1:+.1%}", f"{sum(r < 1 for r in ratios)}/10")
    print("\n### 冷热编辑复测 P95，单位 µs\n")
    summary_2a.edit_table(run / "edits-paired.csv", repeat["rounds"])


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    root = cli.parse_args().root
    sampling.summary(root / "sampling.csv")
    print("\n### 原六组无插桩复测\n")
    summary_2a.validate(root)
    recheck(root)


if __name__ == "__main__":
    main()
