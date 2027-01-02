"""Train idle pad and shared-clock settings on other EG4 layouts, then audit the seventh projection."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from .....evidence_output import save_report
from ....td.reports import require
from ....tdcarry.joint import mount
from ....tdcarry.transport.options import GROUPS
from ....tdcarry.transport.unused import REVISION
from ....tdclock.mesh import inspector
from ....tdpins.compare import run
from .capture import SOURCE

HERE = Path(__file__).resolve().parent


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    actions = parser.add_subparsers(required=True, dest="action")
    train = actions.add_parser("train")
    for label in SOURCE:
        train.add_argument("--"+label, type=Path, required=True)
    audit = actions.add_parser("audit")
    audit.add_argument("--trained", type=Path, required=True)
    args = parser.parse_args()
    archive = args.archive.resolve(strict=True)
    carry = archive/"tdcarry"
    out = args.out.resolve()
    require(os.sched_getaffinity(0) == {3} and out.parent == carry and out.name.startswith("serial-periphery-"),
            "CPU 3 and private output required")
    os.umask(0o077)
    out.mkdir()
    (out/"data").mkdir()
    cmd = inspector()
    for name in ("measure.py", "sequences.py"):
        mount(cmd, HERE/name, name)
    for name in ("audit.py", "properties.py"):
        mount(cmd, HERE.parents[2]/"tdcarry/transport"/name, name)
    if args.action == "train":
        save_report(out/"options.json", json.dumps(GROUPS["pads"])+"\n")
        mount(cmd, out/"options.json", "options.json")
        mount(cmd, carry/"transport-cmd-version-1/original/flow.tcl", "version/original/flow.tcl")
        for label, (folder, adc) in SOURCE.items():
            mount(cmd, getattr(args, label), label)
            mount(cmd, archive/folder/"td/check.pnl", label+".pnl")
            mount(cmd, archive/folder/"td/design.bit", label+".bit")
            mount(cmd, archive/adc, label+".adc")
        mount(cmd, carry/"transport-yadan_monitor-1", "idle")
        mount(cmd, carry/"transport-policies-2/fields.json", "lamp.json")
        mount(cmd, carry/"transport-inv-train-3/data/fields.json", "config.json")
        for key in ("x3y2-12", "x19y30-12"):
            for idx in range(5):
                folder = archive/"tdroutes/clk-mux-td-2"/(key+"-"+str(idx))/"td"
                for leaf in ("check.pnl", "design.bit"):
                    mount(cmd, folder/leaf, f"{key}/{idx}/"+leaf)
    else:
        native = carry/"serial-integrated-native-7"
        require((native/"revision.txt").read_text().strip() == REVISION, "revision")
        for filename in ("extra.json", "controls.json"):
            mount(cmd, args.trained/"data"/filename, filename)
        mount(cmd, carry/"serial-residual-classify-1/private/hypotheses.json", "labels.json")
        mount(cmd, native/"revision.txt", "revision.txt")
        mount(cmd, native/"base/delivery/image.bit", "base.bit")
        mount(cmd, carry/"serial-integrate-7/data/device.toml", "device.toml")
        source = archive/"tddata/special-28e455b1/yadan_monitor/timing-23/td"
        for file in ("design.bit", "design.pnl"):
            mount(cmd, source/file, file)
    result = run([*cmd, "--bind", out/"data", "/out", "/usr/bin/python3", "-SB", "/measure.py", args.action],
                 out/"private.log")
    save_report(out/"report.json", result.stdout)
    require(result.returncode == 0, args.action)


if __name__ == "__main__":
    main()
