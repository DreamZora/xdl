"""Read disjoint historical inputs for the P50 ingress check in a networkless namespace."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from .....evidence_output import save_report
from ....td.reports import require
from ....tdcarry.replay import calibration
from ....tddata.boards import (PILOT, OTHERS, RESERVE, FRESH, SERIAL, SWITCHES,
                              SELECTORS, BOUNDARY, ROUTING, OWNERSHIP, SPECIAL)
from ....tdpins.compare import run

GROUPS = (("pilot-eede0e55", PILOT), ("others-eede0e55", OTHERS),
          ("reserve-7c96323e", RESERVE), ("fresh-8c07a164", FRESH),
          ("serial-78ce7a43", SERIAL), ("switches-b1f8e2f2", SWITCHES),
          ("selectors-7aa78a44", SELECTORS), ("boundary-730dd1cb", BOUNDARY),
          ("routing-c12d9068", ROUTING), ("ownership-99b982b4", OWNERSHIP),
          ("special-28e455b1", SPECIAL))


def main():
    cli = ArgumentParser(description=__doc__)
    for name in ("archive", "out"):
        cli.add_argument("--"+name, type=Path, required=True)
    cli.add_argument("--candidate", type=Path)
    args = cli.parse_args()
    os.umask(0o077)
    args.out = args.out.resolve()
    args.out.mkdir()
    args.original = args.archive/"tddata"
    args.fields = args.archive/"tdhalves/d057b06b/fields.json"
    args.hand = args.original/"others-eede0e55/hand_blink/default-1/td"
    cmd = calibration(args)
    # No hand-lamp control is needed to recover the original table geometry.
    for name in ("/hand.pnl", "/hand.bit"):
        pos = cmd.index(name)
        del cmd[pos-2:pos+1]

    def mount(source, dest):
        cmd.extend(["--ro-bind", source.resolve(strict=True), "/"+dest])

    mount(Path(__file__).with_name("fit.py"), "fit.py")
    mount(Path(__file__).with_name("review.py"), "review.py")
    for name, path in (("inferred.json","tdroutes/grid-own-99b982b4/model/inferred.json"),
                       ("extended.json","tdcarry/routing-verify-1/data/extended.json"),
                       ("full.dmp","tdgraph/b919edc3/td/x0y0_x40y71_dr_object.dmp"),
                       ("joint.toml","tdcarry/join-1/model/expanded/device.toml")):
        mount(args.archive/path, name)
    if args.candidate:
        mount(args.candidate/"data/candidate.json", "candidate.json")
    names = []
    for group, cases in GROUPS:
        for case in cases:
            design, label = case.split("/")
            seed = int(label.split("-")[1])
            if design == "yadan_blink" and seed == 1:
                continue
            training = design != "yadan_blink" and (seed <= 17 or seed == 41)
            if training == bool(args.candidate):
                continue
            names.append(case)
            for ext in ("pnl", "bit"):
                mount(args.original/group/case/"td"/("design."+ext), case+"."+ext)
    save_report(args.out/"cases.json", json.dumps(names)+"\n")
    mount(args.out/"cases.json", "cases.json")
    data = args.out/"data"
    data.mkdir()
    proc = run([*cmd, "--bind", data, "/out", "/usr/bin/python3", "-SB", "/fit.py"], args.out/"worker.log")
    save_report(args.out/"report.json", proc.stdout)
    require(proc.returncode == 0, "key ingress")


if __name__ == "__main__":
    main()
