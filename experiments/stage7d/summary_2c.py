"""Reconcile the 7d.2c arithmetic probes, paired kernel recheck and CLI builds."""

import argparse
import json
from pathlib import Path

from ..legacy_release import source as original
from . import paired, sampling, summary_2a
from .cases import FROZEN
from .measure import digest
from .summary import read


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
    profiles = read(run / "profile.csv", ("case",), keys, 7, FROZEN)
    for case in FROZEN:
        if profile["arithmetic"][case] != sampling.expected_arithmetic(case):
            raise ValueError(f"{case}: inconsistent arithmetic")
        for row in profiles[case,]:
            if (int(row["encoded_bytes"]) != probes["encoded_bytes"][case]
                    or int(row["kernel_ns"]) <= 0 or int(row["settle_ns"]) <= 0
                    or sum(int(row[k]) for k in sampling.PARTS) != int(row["instrumented_ns"])):
                raise ValueError(f"{case}: inconsistent profile")
    paired.summary(run / "paired.csv", probes)
    print("\n### 冷热编辑复测 P95，单位 µs\n")
    summary_2a.edit_table(run / "edits-paired.csv", repeat["rounds"])


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    root = cli.parse_args().root
    sampling.summary(root / "sampling.csv", source=original)
    print("\n### 原六组无插桩复测\n")
    summary_2a.validate(root)
    recheck(root)


if __name__ == "__main__":
    main()
