"""Run an explicit, read-only timing-23 replay in an offline namespace."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from .....evidence_output import save_report
from ....td.reports import require
from ....tdclock.mesh import inspector
from ....tddata.__main__ import LABELS
from ....tddata.sites import TRAIN
from ....tdpins.compare import run

HERE = Path(__file__).resolve().parent
SRC = HERE.parents[2]


def mount(cmd, path, alias):
    cmd.extend(["--ro-bind", path.resolve(strict=True), "/"+alias])


def contrast(cmd, root, out):
    cmd.extend(inspector())
    for src in ("sites", "predict", "workloads"):
        mount(cmd, SRC/"tddata"/(src+".py"), src+".py")
    save_report(out/"tables.json", json.dumps(LABELS)+"\n")
    mount(cmd, out/"tables.json", "tables.json")
    d = root/"tddata"
    mount(cmd, d/"package/inventory/td.log", "package/td.log")
    mount(cmd, root/"tdhalves/d057b06b/fields.json", "fields.json")
    inputs = [("planes/"+name, d/"labels"/name) for name in ("first", *LABELS)]
    for site in TRAIN:
        for case in ("first", "inverse"):
            inputs.append((f"training/{site}/{case}", d/"train-7e3453f5"/site/case))
    for alias, sample in inputs:
        for file in ("sample.json", "td.log", "td/design.pnl", "td/design.bit", "td/gate.area",
                     "td/route.area", "td/gate.v", "td/route.v", "td/route.sdf"):
            mount(cmd, sample/file, f"{alias}/{file}")
    td = d/"special-28e455b1/yadan_monitor/timing-23/td"
    mount(cmd, td/"design.bit", "image.bit")
    mount(cmd, td/"design.pnl", "design.pnl")
    probe = root/"tdcarry/serial-control-mi-target-1/td"
    for file in ("design.bit", "design.pnl", "route.v"):
        mount(cmd, probe/file, "probe/"+file)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    root = args.archive.resolve(strict=True)
    out = args.out.resolve()
    require(out.parent == root/"tdcarry" and out.name.startswith("serial-readback-"), "private output")
    require(os.sched_getaffinity(0) in ({6}, {7}), "taskset -c 6 or 7")
    os.umask(0o077)
    out.mkdir()
    cmd = []
    contrast(cmd, root, out)
    mount(cmd, HERE/"machine.py", "machine.py")
    mount(cmd, HERE/"contrast.py", "contrast.py")
    mount(cmd, SRC.parent/"stage194/eg4/yadan_monitor.xumb", "test.xumb")
    result = run([*cmd, "/usr/bin/python3", "-SB", "/contrast.py"], out/"diagnostics.log")
    save_report(out/"report.json", result.stdout)
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
