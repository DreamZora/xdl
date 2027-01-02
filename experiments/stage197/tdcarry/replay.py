"""Replay two archived divider images in a read-only offline sandbox."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ...evidence_output import save_report
from ..tdclock.mesh import inspector
from ..tddata.__main__ import LABELS
from ..tddata.sites import TRAIN
from ..tdpins.compare import run


def calibration(opts):
    """Mount training inputs only. Target design files belong to replay."""
    save_report(opts.out/"tables.json", json.dumps(LABELS)+"\n")
    command = inspector()

    def mount(path, alias):
        command.extend(["--ro-bind", path.resolve(strict=True), alias])

    here = Path(__file__).resolve().parent
    for name in ("sites", "workloads", "predict"):
        mount(here.parent/"tddata"/(name+".py"), "/"+name+".py")
    mount(here/"feedback.py", "/feedback.py")
    mount(opts.out/"tables.json", "/tables.json")
    mount(opts.original/"package/inventory/td.log", "/package/td.log")
    mount(opts.fields, "/fields.json")
    # The position predictor also checks the actual routed HDL and timings.
    sources = [("planes/"+name, opts.original/"labels"/name) for name in ("first", *LABELS)]
    for site in TRAIN:
        for case in ("first", "inverse"):
            sources.append((f"training/{site}/{case}", opts.original/"train-7e3453f5"/site/case))
    for folder, source in sources:
        for file in ("sample.json", "td.log", "td/design.pnl", "td/design.bit", "td/gate.area",
                     "td/route.area", "td/gate.v", "td/route.v", "td/route.sdf"):
            mount(source/file, f"/{folder}/{file}")
    mount(opts.hand/"design.pnl", "/hand.pnl")
    mount(opts.hand/"design.bit", "/hand.bit")
    return command


def main():
    args = ArgumentParser(description=__doc__)
    for name in ("original", "stable", "hand", "fields", "out"):
        args.add_argument("--"+name, type=Path, required=True)
    opts = args.parse_args()
    os.umask(0o077)
    opts.out.mkdir()
    command = [*calibration(opts), "--ro-bind", (opts.stable/"check.pnl").resolve(), "/target.pnl",
               "--ro-bind", (opts.stable/"design.bit").resolve(), "/target.bit"]

    proc = run([*command, "/usr/bin/python3", "-SB", "/feedback.py"], opts.out/"diagnostics.log")
    save_report(opts.out/"report.json", proc.stdout)
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
