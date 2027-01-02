"""Isolate TD controls and compare with an independently selected ten-bit holdout."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ....evidence_output import save_report
from ...td.reports import require
from ...tdclock.mesh import inspector
from ...tdpins.compare import run
from ..joint import CASES, mount
from .unused import REVISION

HERE = Path(__file__).resolve().parent


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=("prepare", "train", "audit"))
    for field in ("archive", "out", "controls", "training", "first"):
        cli.add_argument("--"+field, type=Path, required=field in ("archive", "out"))
    args = cli.parse_args()
    require(os.sched_getaffinity(0) == {3}, "pin to CPU 3")
    archive = args.archive.resolve(strict=True)
    out = args.out.resolve()
    require(out.parent == archive/"tdcarry" and out.name.startswith("transport-"), "private output")
    os.umask(0o077)
    out.mkdir()
    reader = inspector()
    for file in ("diagnose.py", "audit.py"):
        mount(reader, HERE/file, file)
    for label, folder in (("hand", "hand_blink"), ("serial", "yadan_monitor")):
        path = archive/"tdroutes/clk-full-id-2"/folder/"td"
        mount(reader, path/"check.pnl", label+".pnl")
        mount(reader, archive/"td/20270101-066b90fb"/folder/"default-1/inputs/top.adc", label+".adc")
        mount(reader, path/"design.bit", label+".bit")
    for label, name in (("simple", "tdpins/single-163c60f9/first"), ("local", "tdclock/first-b4778b87/x1y56z0/0")):
        path = archive/name
        if args.first and label == "simple":
            mount(reader, args.first/"simple/simple_base/td/check.pnl", label+".pnl")
        else:
            mount(reader, path/"td/design.pnl", label+".pnl")
        mount(reader, path/"truth.adc", label+".adc")
        mount(reader, path/"td/design.bit", label+".bit")
    if args.action == "train":
        for key in ("simple", "hand", "serial"):
            batch = args.first if args.first and key != "simple" else args.controls
            mount(reader, batch/key, "controls/"+key)
    if args.action == "audit":
        root = archive/"tdcarry"
        mount(reader, args.training/"data/fields.json", "fields.json")
        mount(reader, root/"modes-outside-1/data/cross.json", "cross.json")
        require((root/"connected-9/revision.txt").read_text().strip() == REVISION, "connected revision")
        mount(reader, root/"connected-9/data/device.toml", "input.toml")
        for name in CASES:
            mount(reader, root/"connected-9"/name/"delivery/image.bit", "native/"+name)
            for leaf in ("design.bit", "check.pnl"):
                mount(reader, root/"join-td-1"/name/"td"/leaf, name+"/"+leaf)
        save_report(out/"cases.json", json.dumps(CASES)+"\n")
        mount(reader, out/"cases.json", "cases.json")
    (out/"data").mkdir()
    result = run([*reader, "--bind", out/"data", "/data", "/usr/bin/python3", "-SB", "/diagnose.py",
                  args.action], out/"step.log")
    save_report(out/"report.json", result.stdout)
    require(result.returncode == 0, args.action)


if __name__ == "__main__":
    main()
