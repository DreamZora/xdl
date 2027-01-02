"""Collect independent permutations for a single user-authored fixed LUT."""
import argparse
from itertools import permutations
import os
from pathlib import Path

from ..tdpins.__main__ import collect

HELD = ("2453", "3524", "4235", "5342")
TRAIN = sorted(set(map("".join, permutations("2345"))) - set(HELD))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for field in ("td-root", "license-dir", "out"):
        cli.add_argument("--" + field, type=Path, required=True)
    cli.add_argument("group", choices=("train", "held", "edit", "moves", "turn", "outputs", "neighbor", "distant"))
    args = cli.parse_args()
    if any(args.out.resolve().is_relative_to(p.resolve()) for p in (args.td_root, args.license_dir)):
        cli.error("keep results outside TD")
    os.umask(0o077)
    args.out.mkdir()
    if args.group in ("turn", "outputs", "neighbor", "distant"):
        which = args.group == "neighbor"
        outputs = {"turn": [10], "outputs": [11,12,13], "neighbor": [10,11,12,13], "distant": [14,16,17,18]}
        for output in outputs[args.group]:
            for order in (("3452", "4532") if which else ("3425", "4523")):
                for table in ("0962", "F69D"):
                    prefix = "" if args.group == "turn" else f"{output}/"
                    if collect(args, f"{prefix}{order}/{table}", table, order,
                               location="x1y57z0" if which else "x1y57z1", output=output):
                        return 1
        return 0
    if args.group == "moves":
        for site in ("x1y56z1", "x2y56z0", "x1y55z0"):
            for order in HELD:
                for table in ("0962", "F69D"):
                    if collect(args, f"{site}/{order}/{table}", table, order, location=site):
                        return 1
        return collect(args, "restore", "0962", "2345", location="x1y56z0")
    if args.group == "edit":
        jobs = [(k, "8963", k) for k in HELD] + [("restore", "0962", "2345")]
    else:
        jobs = [(k, "0962", k) for k in (HELD if args.group == "held" else TRAIN)]
    for name, truth, order in jobs:
        if collect(args, name, truth, order, location="x1y56z0"):
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
