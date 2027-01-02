"""Offline preparation and independent recovery of the serial monitor's state fields."""
import argparse
import fcntl
import os
from pathlib import Path

from .....evidence_output import save_report
from ....tddata.boards import PILOT, OTHERS, RESERVE, FRESH
from ...alias.__main__ import GROUPS
from ....td.reports import require
from ....tdcarry.joint import mount
from ....tdcarry.replay import calibration
from ....tdclock.mesh import inspector
from ....tdpins.compare import run

HERE = Path(__file__).resolve().parent
SRC = HERE.parents[2]


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("archive", "out"):
        cli.add_argument("--"+name, type=Path, required=True)
    commands = cli.add_subparsers(required=True, dest="action")
    commands.add_parser("prepare")
    verify = commands.add_parser("verify")
    verify.add_argument("--prepared", type=Path, required=True)
    verify.add_argument("--native", type=Path, required=True)
    args = cli.parse_args()
    args.archive = args.archive.resolve(strict=True)
    carry = args.archive/"tdcarry"
    args.out = args.out.resolve()
    require(args.out.parent == carry and args.out.name.startswith("serial-state-"), "private archive")
    require(os.sched_getaffinity(0) == {3}, "taskset -c 3")
    os.umask(0o077)
    with (args.archive/".td-session.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        args.out.mkdir()
        target = args.archive/"tddata/special-28e455b1/yadan_monitor/timing-23/td"
        if args.action == "prepare":
            generate(args, carry, target)
        else:
            verify_delivery(args, target)


def generate(args, carry, target):
    data = args.out/"data"
    data.mkdir()
    args.original = args.archive/"tddata"
    args.hand = args.original/"others-eede0e55/hand_blink/default-1/td"
    args.fields = args.archive/"tdhalves/d057b06b/fields.json"
    prepare = calibration(args)
    for name in ("access","inferred","fixtures","reader"):
        mount(prepare, SRC/"tdclock"/(name+".py"), name+".py")
    mount(prepare, carry/"serial-control-vendor-1", "alias")
    mount(prepare, carry/"serial-control-mi-sr-reload-1", "resets")
    mount(prepare, carry/"serial-control-mi-sr-1/data", "requests")
    mount(prepare, HERE/"access_words.py", "access_words.py")
    mount(prepare, carry/"serial-source-archive-1/cases.json", "cases.json")
    mount(prepare, carry/"serial-source-archive-1/data", "history")
    earlier = [("pilot-eede0e55",PILOT), ("others-eede0e55",OTHERS),
               ("reserve-7c96323e",RESERVE), ("fresh-8c07a164",FRESH)]
    for folder,names in earlier+GROUPS:
        for name in names:
            if name != "yadan_monitor/timing-23":
                mount(prepare, args.original/folder/name/"td/design.pnl", "plans/"+name)
    mount(prepare, HERE/"plan.py", "plan.py")
    mount(prepare, SRC/"tdcarry/source_check.py", "source_check.py")
    mount(prepare, target/"design.pnl", "target.pnl")
    mount(prepare, args.archive/"tdpads/serial-settings-read-1/data/fields.json", "settings.json")
    mount(prepare, args.archive/"tdpads/serial-extra-1/data/selected.json", "pads.json")
    for name, path in dict(training="select-training-2",test="select-test-2",
                           initial_training="select-training-1",initial_test="select-test-1").items():
        mount(prepare, carry/path, "selectors/"+name)
    mount(prepare, carry/"serial-logic-captures-1", "fx")
    for key, path in dict(ledger="serial-inventory-2/data/ledger", words="modes-enable-fields-2/data/words",
                          half="serial-clocks-halves-1/data/halves",
                          logic="serial-logic-plan-1/data/functions").items():
        mount(prepare, carry/(path+".json"), key+".json")
    mount(prepare, args.archive/"tdclock/5db6a3ee/training.json", "controls.json")
    mount(prepare, args.archive/"tdclock/217761e7/constants.json", "codes.json")
    result = run([*prepare, "--bind", data, "/out", "/usr/bin/python3", "-SB", "/plan.py"],
                 args.out/"prepare.log")
    require(result.returncode == 0, "state fields")
    save_report(args.out/"inventory.json", result.stdout)


def verify_delivery(args, target):
    data = args.prepared.resolve(strict=True)/"data"
    native = args.native.resolve(strict=True)
    revision = (native/"revision.txt").read_text().strip()
    require(revision == "b8f04b7f200c143107c438f57d84cf327f44d7a753a3f26c6f08b3200cfb8757", "Actions revision")
    audit = inspector()
    mount(audit, SRC/"tdcarry/whole/check.py", "whole.py")
    mount(audit, native/"base/delivery", "native")
    mount(audit, HERE/"verify.py", "verify.py")
    mount(audit, data, "data")
    mount(audit, target/"design.bit", "target.bit")
    result = run([*audit, "/usr/bin/python3", "-SB", "/verify.py"], args.out/"verify.log")
    require(result.returncode == 0, "verification")
    save_report(args.out/"report.json", result.stdout)


if __name__ == "__main__":
    main()
