"""Recover new routing assignments and classify residuals in the offline comparison."""
from argparse import ArgumentParser
import os
from pathlib import Path

from ....evidence_output import save_report
from ...td.reports import require
from ...tdpins.compare import run
from ...tdroutes.divider.__main__ import mounts
from ..joint import mount
from ..change import REVISION


def main():
    parser = ArgumentParser(description=__doc__)
    for label in ("archive", "out"):
        parser.add_argument("--"+label, type=Path, required=True)
    parser.add_argument("--combined", type=int, help="also inspect a verified connected run")
    args = parser.parse_args()
    args.archive = args.archive.resolve(strict=True)
    current = args.archive/"tdcarry"
    args.out = args.out.resolve()
    if args.out.parent != current or not args.out.name.startswith("whole-"):
        parser.error("use a fresh whole-* directory inside the private tdcarry archive")
    if os.sched_getaffinity(0) != {3}:
        parser.error("run with taskset -c 3")
    os.umask(0o077)
    args.out.mkdir()
    args.passes = True
    args.action = main
    args.extended = current/"routing-verify-1"
    shared = mounts(args)
    here = Path(__file__).resolve().parent
    for source, target in ((here/"scope.py", "scope.py"), (here/"classify.py", "classify.py"),
                           (here/"check.py", "prior.py"),
                           (here.parent.parent/"tdroutes/divider/read.py", "routes.py"),
                           (current/"join-prod-1/revision.txt", "revision.txt"),
                           (current/"join-1/model/expanded/device.toml", "expanded.toml"),
                           (current/"join-1/model/pilot/device.toml", "pilot.toml"),
                           (args.archive/"tdclock/5db6a3ee/training.json", "controls.json")):
        mount(shared, source, target)
    if args.combined is not None:
        merged = current / f"connected-{args.combined}"
        mount(shared, merged/"data/device.toml", "combined.toml")
        mount(shared, merged/"revision.txt", "combined-revision.txt")
        for file in ("image.bit", "report.json", "layout.json", "circuit.json"):
            mount(shared, merged/"base/delivery"/file, "base/combined/"+file)
    for case in ("base", "zero", "clock", "both", "one", "single", "restore"):
        mount(shared, current/"join-td-1"/case/"td/design.bit", case+"/td.bit")
        for label in ("pilot", "expanded"):
            root = current/"join-prod-1"/label/case/"delivery"
            for file in ("image.bit", "report.json", "layout.json", "circuit.json"):
                mount(shared, root/file, f"{case}/{label}/{file}")
    proc = run([*shared, "/usr/bin/python3", "-SB", "/classify.py", REVISION], args.out/"private.log")
    save_report(args.out/"report.json", proc.stdout)
    require(proc.returncode == 0, "readback")


if __name__ == "__main__":
    main()
