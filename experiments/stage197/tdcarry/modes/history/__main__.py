"""Run independent, read-only selection checks against the archived TD batches."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from .....evidence_output import save_report
from ....td.reports import require
from ....tdclock.mesh import inspector
from ....tddata import boards
from ....tddata.__main__ import LABELS
from ....tddata.sites import TRAIN
from ....tdpins.compare import run

HERE = Path(__file__).resolve().parent
SRC = HERE.parents[2]
SEEN = {"hand_blink/default-1", "yadan_blink/default-1"}
BATCHES = {
    "early": [("pilot-eede0e55", boards.PILOT), ("others-eede0e55", boards.OTHERS),
              ("reserve-7c96323e", boards.RESERVE), ("fresh-8c07a164", boards.FRESH)],
    "middle": [("serial-78ce7a43", boards.SERIAL), ("switches-b1f8e2f2", boards.SWITCHES),
               ("selectors-7aa78a44", boards.SELECTORS), ("boundary-730dd1cb", boards.BOUNDARY)],
    "late": [("routing-c12d9068", boards.ROUTING), ("ownership-99b982b4", boards.OWNERSHIP),
             ("special-28e455b1", boards.SPECIAL)],
}


def entries():
    groups = {"seen": {}, "early": {}, "middle": {}, "late": {}}
    names = set()
    for group, batches in BATCHES.items():
        for folder, cases in batches:
            for case in cases:
                require(case not in names, "repeated design/preference/seed")
                names.add(case)
                groups["seen" if case in SEEN else group][case] = folder
    require(list(map(len, groups.values())) == [2, 52, 108, 72], "wrong layout sets")
    return groups


def check_group(args, name, cases):
    folder = args.out/name
    folder.mkdir()
    command = inspector()

    def mount(src, target):
        command.extend(["--ro-bind", src.resolve(strict=True), "/"+target])

    # Same origin and five training shifts as tdcarry/replay.py, but no lamp
    # reference and no field discovery or training samples for L modes.
    save_report(folder/"tables.json", json.dumps(LABELS)+"\n")
    save_report(folder/"cases.json", json.dumps(list(cases))+"\n")
    for module in ("sites", "workloads", "predict"):
        mount(SRC/"tddata"/(module+".py"), module+".py")
    mount(SRC/"tdcarry/feedback.py", "feedback.py")
    mount(HERE/"read.py", "read.py")
    mount(args.controls, "controls.json")
    mount(folder/"tables.json", "tables.json")
    mount(folder/"cases.json", "cases.json")
    mount(args.original/"package/inventory/td.log", "package/td.log")
    origins = [("planes/"+tag, args.original/"labels"/tag) for tag in ("first", *LABELS)]
    for site in TRAIN:
        for tag in ("first", "inverse"):
            origins.append((f"training/{site}/{tag}", args.original/"train-7e3453f5"/site/tag))
    for label, root in origins:
        for filename in ("sample.json", "td.log", "td/design.pnl", "td/design.bit", "td/gate.area",
                         "td/route.area", "td/gate.v", "td/route.v", "td/route.sdf"):
            mount(root/filename, label+"/"+filename)
    for case, archive in cases.items():
        for path in ("sample.json", "td/design.pnl", "td/design.bit"):
            mount(args.original/archive/case/path, f"archive/{case}/{path}")
    private = folder/"private"
    private.mkdir()
    proc = run([*command, "--bind", private, "/private", "/usr/bin/python3", "-SB", "/read.py"],
               folder/"read.log")
    if proc.stdout:
        save_report(folder/"report.json", proc.stdout)
    require(proc.returncode == 0, name+": see private read.log")
    return json.loads(proc.stdout)


def main():
    cli = ArgumentParser(description=__doc__)
    for path in ("original", "controls", "out"):
        cli.add_argument("--"+path, type=Path, required=True)
    args = cli.parse_args()
    os.umask(0o077)
    args.out = args.out.resolve()
    args.out.mkdir()
    require(os.sched_getaffinity(0) == {3}, "run this comparison on logical CPU 3")
    reports = {name: check_group(args, name, cases) for name, cases in entries().items()}
    save_report(args.out/"report.json", json.dumps(reports, indent=2)+"\n")
    require(all(group["consistent"] for group in reports.values()), "selection differences: see report.json")


if __name__ == "__main__":
    main()
