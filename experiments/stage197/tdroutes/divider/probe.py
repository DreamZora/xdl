"""Targeted cross-location checks on the six outstanding data-source cases."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ....evidence_output import save_report
from ...td.reports import require
from ...tddata.boards import (PILOT, OTHERS, RESERVE, FRESH, SERIAL, SWITCHES, SELECTORS,
                              BOUNDARY, ROUTING, OWNERSHIP, SPECIAL)
from ...tdpins.compare import run
from .__main__ import HERE, mounts


ARCHIVES = [("pilot-eede0e55", PILOT), ("others-eede0e55", OTHERS),
            ("reserve-7c96323e", RESERVE), ("fresh-8c07a164", FRESH),
            ("serial-78ce7a43", SERIAL), ("switches-b1f8e2f2", SWITCHES),
            ("selectors-7aa78a44", SELECTORS), ("boundary-730dd1cb", BOUNDARY),
            ("routing-c12d9068", ROUTING), ("ownership-99b982b4", OWNERSHIP),
            ("special-28e455b1", SPECIAL)]


def inventory(args):
    cmd = mounts(args)
    cases = []
    for folder, items in ARCHIVES:
        for name in items:
            if name == "yadan_blink/default-1":
                continue
            root = args.original/folder/name/"td"
            cmd.extend(["--ro-bind", root/"design.pnl", "/history/"+name])
            if args.measure:
                cmd.extend(["--ro-bind", root/"design.bit", "/registered/"+name])
            cases.append(name)
    save_report(args.out/"cases.json", json.dumps(cases)+"\n")
    if args.measure:
        for label, filename in [("controls", "5db6a3ee/training"), ("constants", "217761e7/constants")]:
            cmd.extend(["--ro-bind", args.archive/"tdclock"/(filename+".json"), "/"+label+".json"])
    if args.measure:
        # Each part checks its complete payload and both independent file
        # checksums before a separate process can use the observation.
        (args.out/"samples").mkdir()
        for batch in range(0,len(cases),60):
            trial = run([*cmd, "--ro-bind", HERE/"inspect_routes.py", "/inspect_routes.py",
                         "--ro-bind", HERE/"offsite.py", "/offsite.py",
                         "--ro-bind", args.out/"cases.json", "/cases.json",
                         "--bind", args.out/"samples", "/verified",
                         "/usr/bin/python3", "-SB", "/offsite.py", str(batch)], args.out/f"sample-{batch}.log")
            require(trial.returncode == 0, "archive read")
        cmd.extend(["--ro-bind", args.out/"samples", "/verified"])
    proc = run([*cmd, "--ro-bind", HERE/"inspect_routes.py", "/inspect_routes.py",
                "--ro-bind", HERE/"offsite.py", "/offsite.py",
                "--ro-bind", args.out/"cases.json", "/cases.json", "--bind", args.out/"data", "/out",
                "/usr/bin/python3", "-SB", "/offsite.py" if args.measure else "/inspect_routes.py"],
               args.out/"inventory.log")
    save_report(args.out/"inventory.json", proc.stdout)
    require(proc.returncode == 0, "route census")


def prepare(args):
    cmd = mounts(args)
    cases = []
    for folder, items in ARCHIVES:
        for name in items:
            if name == "yadan_blink/default-1":
                continue
            root = args.original/folder/name/"td"
            board = name.split("/")[0]
            adc = args.archive/"td/20270101-066b90fb"/board/"default-1/inputs/top.adc"
            cmd.extend(["--ro-bind", root/"design.pnl", "/history/"+name, "--ro-bind", adc, "/pins/"+name])
            cases.append(name)
    save_report(args.out/"cases.json", json.dumps(cases)+"\n")
    proc = run([*cmd, "--ro-bind", HERE/"inspect_routes.py", "/inspect_routes.py",
                "--ro-bind", HERE/"detours.py", "/detours.py",
                "--ro-bind", (args.observations/"data/observations.json").resolve(strict=True), "/samples.json",
                "--ro-bind", args.out/"cases.json", "/cases.json", "--bind", args.out/"data", "/out",
                "/usr/bin/python3", "-SB", "/detours.py"], args.out/"prepare.log")
    save_report(args.out/"inventory.json", proc.stdout)
    require(proc.returncode == 0, "detour generation")


def review(args):
    from ...tdcarry.replay import calibration
    args.original = args.archive/"tddata"
    args.fields = args.archive/"tdhalves/d057b06b/fields.json"
    args.hand = args.original/"others-eede0e55/hand_blink/default-1/td"
    cmd = calibration(args)
    groups = {key:[case for _,names in subset for case in names]
              for key,subset in (("initial",ARCHIVES[:4]), ("training",ARCHIVES[4:8]), ("other",ARCHIVES[8:]))}
    save_report(args.out/"batches.json", json.dumps(groups)+"\n")
    cmd.extend(["--ro-bind", args.out/"batches.json", "/batches.json"])
    for folder, items in ARCHIVES:
        for name in items:
            if name != "yadan_blink/default-1":
                cmd.extend(["--ro-bind",args.original/folder/name/"td/design.bit", "/original/"+name])
    src = HERE.parents[1]
    for path, alias in [(HERE/"measure.py","measure.py"), (HERE/"learn.py","learn.py"),
                        (HERE/"inspect_routes.py","inspect_routes.py"),(HERE/"paths.py","paths.py"),
                        (src/"tdcarry/model.py","model.py"),(src/"tdclock/system_check.py","system_check.py"),
                        (args.observations/"data/observations.json","samples.json"),
                        (args.detours/"data","requested"),(args.vendor,"vendor")]:
        cmd.extend(["--ro-bind",path.resolve(strict=True), "/"+alias])
    for name in ("same","audit","conductors","gaps","sources","tiles","coverage","separate"):
        cmd.extend(["--ro-bind", HERE.parent/(name+".py"), "/"+name+".py"])
    proc = run([*cmd, "--bind", args.out/"data", "/out", "/usr/bin/python3", "-SB", "/measure.py"],
               args.out/"review.log")
    save_report(args.out/"report.json", proc.stdout)
    require(proc.returncode == 0, "physical evidence")


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--archive", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    steps = cli.add_subparsers(required=True)
    scan = steps.add_parser("inventory")
    scan.set_defaults(action=inventory)
    scan.add_argument("--measure", action="store_true")
    alt = steps.add_parser("detours")
    alt.set_defaults(action=prepare)
    alt.add_argument("--observations", type=Path, required=True)
    verify = steps.add_parser("review")
    verify.set_defaults(action=review)
    for name in ("observations", "detours", "vendor"):
        verify.add_argument("--"+name, type=Path, required=True)
    args = cli.parse_args()
    args.archive = args.archive.resolve(strict=True)
    args.extended = args.archive/"tdcarry/routing-verify-1"
    args.passes = True
    args.out = args.out.resolve()
    os.umask(0o077)
    args.out.mkdir()
    (args.out/"data").mkdir()
    args.action(args)


if __name__ == "__main__":
    main()
