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
    cli.add_argument("action", choices=("controls","training"))
    for field in ("out","archive"):
        cli.add_argument("--"+field,type=Path,required=True)
    cli.add_argument("--samples",type=Path)
    args = cli.parse_args()
    os.umask(0o077)
    out = args.out.resolve()
    out.mkdir()
    archive = args.archive.resolve(strict=True)
    args.out = out
    args.original = archive/"tddata"
    args.fields = archive/"tdhalves/d057b06b/fields.json"
    args.hand = args.original/"others-eede0e55/hand_blink/default-1/td"
    trial = args.action == "training"
    command = calibration(args) if trial else inspector()
    for key, path in SAMPLES.items():
        command.extend(["--ro-bind", archive/"tddata"/path/"td/design.pnl", "/"+key+".pnl"])
        if trial:
            command.extend(["--ro-bind", archive/"tddata"/path/"td/design.bit", "/"+key+".bit"])
    command.extend(["--ro-bind", HERE/"branches.py", "/branches.py"])
    if trial:
        command.extend(["--ro-bind", args.samples.resolve(strict=True), "/samples",
                        "--ro-bind", HERE/"pads.py","/pads.py","--ro-bind",HERE/"measured.py","/measured.py",
                        "--ro-bind",archive/"tdcarry/reset-plan-1/data/device.toml","/before/device.toml",
                        "--ro-bind",archive/"tdroutes/grid-own-99b982b4/model/inferred.json","/profiles.json",
                        "--ro-bind",archive/"tdgraph/b919edc3/td/x0y0_x40y71_dr_object.dmp","/graph"])
    else:
        command.extend(["--ro-bind", archive/"td/20270101-066b90fb/hand_blink/default-7/inputs/top.adc", "/adc"])
    (out/"samples").mkdir()
    filename = "/measured.py" if trial else "/branches.py"
    proc = run([*command,"--bind",out/"samples","/out","/usr/bin/python3","-SB",filename,args.action],
               out/"check.log")
    if proc.stdout:
        save_report(out/"report.json",proc.stdout)
    require(proc.returncode == 0, args.action)


if __name__ == "__main__":
    main()
