"""Run the physically isolated pad route experiments."""
from argparse import ArgumentParser
from pathlib import Path
import os

from ...evidence_output import save_report
from ..td.reports import require
from ..tdclock.mesh import inspector
from ..tdpins.compare import run
from ..tdcarry.replay import calibration

HERE = Path(__file__).resolve().parent
SAMPLES = {"d": "others-eede0e55/hand_blink/default-7", "ce":"others-eede0e55/hand_blink/default-41",
           "rst":"reserve-7c96323e/hand_blink/timing-41"}


def main():
    cli = ArgumentParser(description=__doc__)
    for name in ("out", "archive"):
        cli.add_argument("--"+name, type=Path, required=True)
    steps = cli.add_subparsers(dest="action", required=True)
    for name, options in (("controls", ()), ("training", ("samples",)), ("prepare", ("training",)),
                          ("references", ("production",)), ("audit", ("samples","training","production","prior","old"))):
        sub = steps.add_parser(name)
        for option in options:
            sub.add_argument("--"+option, type=Path, required=True)
    args = cli.parse_args()
    os.umask(0o077)
    args.out = out = args.out.resolve()
    out.mkdir()
    archive = args.archive.resolve(strict=True)
    args.original = archive/"tddata"
    args.fields = archive/"tdhalves/d057b06b/fields.json"
    args.hand = args.original/"others-eede0e55/hand_blink/default-1/td"
    action = args.action
    command = calibration(args) if action=="training" else inspector()

    def mount(path, alias):
        command.extend(["--ro-bind",path.resolve(strict=True),"/"+alias])

    for name in ("branches", "pads", "measured", "selection", "port_map"):
        mount(HERE/(name+".py"), name+".py")
    if action in ("controls","training"):
        for key, path in SAMPLES.items():
            mount(args.original/path/"td/design.pnl", key+".pnl")
            if action=="training":
                mount(args.original/path/"td/design.bit", key+".bit")
        mount(archive/"td/20270101-066b90fb/hand_blink/default-7/inputs/top.adc", "adc")
    if action in ("training","audit"):
        mount(args.samples, "samples")
        mount(archive/"tdgraph/b919edc3/td/x0y0_x40y71_dr_object.dmp", "graph")
    if action in ("training","prepare","audit"):
        source = "reset-plan-1" if action == "training" else "reset-plan-2"
        mount(archive/"tdcarry"/source/"data", "before")
    if action=="training":
        mount(archive/"tdroutes/grid-own-99b982b4/model/inferred.json", "profiles.json")
    if action in ("prepare","audit"):
        mount(args.training/"samples/codes.json", "codes.json")
    if action in ("references","audit"):
        mount(archive/"td/20270101-066b90fb/yadan_blink/default-1/inputs/top.adc", "adc")
        mount(archive/"tdroutes/divider-td-1/base/td/check.pnl", "original")
        mount(archive/"tdroutes/divider-td-1/all/td/check.pnl", "cores")
        mount(args.production/"status.json", "status.json")
    if action=="audit":
        mount(args.production, "native")
        mount(args.prior, "prior")
        mount(args.old, "old")
        mount(archive/"tdcarry/reset-plan-1/data/device.toml", "earlier.toml")
        mount(HERE.parent/"tdclock/fanout_check.py","fanout.py")
        mount(HERE/"read_paths.py","read_paths.py")
    folder = out/("data" if action=="prepare" else "samples")
    folder.mkdir()
    main_file = dict(controls="branches", training="measured", audit="read_paths").get(action, "port_map")
    proc = run([*command,"--bind",folder,"/out","/usr/bin/python3","-SB","/"+main_file+".py",action],
               out/"check.log")
    if proc.stdout:
        save_report(out/"report.json",proc.stdout)
    require(proc.returncode == 0, action)


if __name__ == "__main__":
    main()
