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


def isolated():
    cmd = ["--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
           "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64", "--chdir", "/tmp"]
    mount(cmd, SRC/"td/frames.py", "frames.py")
    return cmd


def independent(root, out, version, state, explicit):
    carry = root/"tdcarry"
    build = isolated()
    mount(build, HERE/"prepare.py", "prepare.py")
    mount(build, carry/"serial-port-map-1/data/ports.json", "ports.json")
    mount(build, carry/"serial-logic-plan-1/data/functions.json", "functions.json")
    mount(build, carry/f"serial-state-{state}/data/book.json", "book.json")
    model = "serial-explicit" if explicit else "serial-integrate"
    mount(build, carry/f"{model}-{version}/data/device.toml", "device.toml")
    arch = out/"data"
    arch.mkdir()
    proc = run([*build, "--bind", arch, "/out", "/usr/bin/python3", "-SB", "/prepare.py"], out/"prepare.log")
    require(proc.returncode == 0, "architecture")
    cmd = isolated()
    mount(cmd, arch/"architecture.json", "architecture.json")
    source = "serial-explicit-native" if explicit else "serial-integrated-native"
    mount(cmd, carry/f"{source}-{version}/base/delivery/image.bit", "image.bit")
    mount(cmd, SRC/"tdcarry/standalone/decode.py", "decode.py")
    return cmd


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    group = parser.add_mutually_exclusive_group()
    for label in ("anonymous", "explicit"):
        group.add_argument("--"+label, nargs=2, type=int, metavar=("PROJECTION", "STATE"))
    args = parser.parse_args()
    root = args.archive.resolve(strict=True)
    out = args.out.resolve()
    require(out.parent == root/"tdcarry" and out.name.startswith("serial-readback-"), "private output")
    require(os.sched_getaffinity(0) in ({6}, {7}), "taskset -c 6 or 7")
    os.umask(0o077)
    out.mkdir()
    if args.anonymous or args.explicit:
        cmd = independent(root, out, *(args.anonymous or args.explicit), explicit=bool(args.explicit))
        worker = "anonymous.py"
    else:
        cmd = []
        contrast(cmd, root, out)
        worker = "contrast.py"
    mount(cmd, HERE/"machine.py", "machine.py")
    mount(cmd, HERE/worker, worker)
    mount(cmd, SRC.parent/"stage194/eg4/yadan_monitor.xumb", "test.xumb")
    result = run([*cmd, "/usr/bin/python3", "-SB", "/"+worker], out/"diagnostics.log")
    save_report(out/"report.json", result.stdout)
    if args.explicit and result.returncode == 0:
        report = json.loads(result.stdout)
        require(report["complete"] and report["receivers"] == 461 and report["auxiliary_luts"] == 1,
                "no explicit MI drive")
        control = root/"tdcarry/serial-control-mi-explicit-td-1/zero/td/design.bit"
        mount(cmd, control, "control.bit")
        mount(cmd, HERE/"vendor.py", "vendor.py")
        comparison = run([*cmd, "/usr/bin/python3", "-SB", "/vendor.py"], out/"control.log")
        save_report(out/"control.json", comparison.stdout)
        return comparison.returncode
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
