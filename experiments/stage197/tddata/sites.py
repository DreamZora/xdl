"""Acquire same-site pairs at predefined positions using ordinary ADC constraints."""
import argparse
import os
from pathlib import Path

TRAIN = ("x2y56z0", "x1y55z0", "x1y56z1", "x9y56z0", "x1y35z0")
TEST = ("x3y54z0", "x7y59z1", "x10y57z0", "x15y53z1", "x18y32z0",
        "x26y18z1", "x38y4z0", "x39y70z1")
BOUNDARIES = ("x1y1z1", "x2y17z1", "x3y18z0", "x5y19z1", "x7y35z0", "x11y36z1",
              "x14y37z0", "x17y52z1", "x23y53z0", "x25y54z1", "x33y55z0", "x39y69z0")
SAMPLES = dict(first="0962", inverse="F69D", check="A6C5")


def main():
    from ..tdpins.__main__ import collect
    from .__main__ import LABELS
    cli = argparse.ArgumentParser(description=__doc__)
    for field in ("td-root", "license-dir", "out"):
        cli.add_argument("--"+field, type=Path, required=True)
    groups = dict(train=TRAIN, test=TEST, boundaries=BOUNDARIES)
    cli.add_argument("--group", choices=groups, required=True)
    args = cli.parse_args()
    if any(args.out.resolve().is_relative_to(p.resolve()) for p in (args.td_root, args.license_dir)):
        cli.error("keep results outside TD")
    os.umask(0o077)
    args.out.mkdir()
    for site in groups[args.group]:
        samples = {k: SAMPLES[k] for k in ("first", "inverse")}
        if args.group != "train":
            samples["check"] = SAMPLES["check"]
            if site == groups[args.group][1]:
                samples.update(LABELS)
        for name, table in samples.items():
            if collect(args, site+"/"+name, table, "2345", location=site):
                return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
