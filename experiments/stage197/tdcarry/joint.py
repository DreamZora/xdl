"""Join three measured, disjoint controls with two frozen graph sizes. Offline TD only."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ...evidence_output import save_report
from ...stage133bind.sandbox import libs
from ..td.reports import require
from ..tdpins.compare import run
from ..tdclock.mesh import inspector
from ..tdroutes.divider.__main__ import mounts
from .change import REVISION
from .native import HERE

# (comparison key, initial counter, clock assignment, changed primary bits)
CASES = dict(base=[3, 0, "base", 0], zero=[0, 0, "base", 2], clock=[0, 0, "all", 49],
             both=[0, 4194305, "all", 51], one=[1, 4194305, "all", 51],
             single=[1, 0, "base", 2], restore=[3, 0, "restore", 0])


def mount(command, path, target):
    command.extend(["--ro-bind", path.resolve(strict=True), "/"+target])


def worker(args, command):
    save_report(args.out/"cases.json", json.dumps(CASES)+"\n")
    mount(command, args.out/"cases.json", "cases.json")
    mount(command, HERE/"joined.py", "joined.py")
    mount(command, HERE/"edit.py", "edit.py")
    result = run([*command, "/usr/bin/python3", "-SB", "/joined.py", args.action], args.out/"worker.log")
    save_report(args.out/"report.json", result.stdout)
    require(result.returncode == 0, args.action)


def join(args):
    cmd = inspector()
    mount(cmd, HERE/"model.py", "model.py")
    mount(cmd, HERE/"feedback.py", "feedback.py")
    for name in ("sites", "predict", "workloads"):
        mount(cmd, HERE.parent/"tddata"/(name+".py"), name+".py")
    mount(cmd, args.editable/"tables.json", "tables.json")
    mount(cmd, args.editable/"model/normal.toml", "programmable.toml")
    mount(cmd, args.selectors/"device.toml", "sources.toml")
    mount(cmd, args.pads/"device.toml", "pads.toml")
    for label in ("pilot", "expanded"):
        mount(cmd, getattr(args, label)/"device.toml", label+".toml")
        mount(cmd, getattr(args, label)/"open.json", label+".json")
    for name in ("base", "all", "restore"):
        mount(cmd, args.selectors/(name+".json"), name+".json")
    (args.out/"model").mkdir()
    worker(args, [*cmd, "--bind", args.out/"model", "/out"])


def produce(args):
    require((args.kit/"revision.txt").read_text().strip() == REVISION, "program")
    exe = (args.kit/"xumi").resolve(strict=True)
    save_report(args.out/"revision.txt", REVISION+"\n")
    mounts = ["--ro-bind", exe, "/xumi", *libs([exe]), "--chdir", "/work"]
    record = {}
    for name in ("pilot", "expanded"):
        folder = (args.prepared/"model"/name).resolve(strict=True)
        root = args.out/name
        root.mkdir()
        build = run(["--bind", root, "/work", *mounts, "--ro-bind", folder/"device.toml", "/part/device.toml",
                     "/xumi", "device", "compile", "/part", "--out", "pack"], root/"compile.log")
        require(build.returncode == 0, "device compilation")
        statuses = record[name] = {}
        for case, (key, init, clock, _) in (CASES | {"open":[3,0,"open",0], "conflict":[3,0,"base",0]}).items():
            dest = root/case
            dest.mkdir()
            pack = (folder/"conflict.toml", "/part/device.toml") if case == "conflict" else (root/"pack", "/part")
            task = run(["--bind", dest, "/work", *mounts, "--ro-bind", *pack,
                        "--ro-bind", HERE/"divider.xum", "/divider.xum",
                        "--ro-bind", folder/(clock+".json"), "/pins.json",
                        "/xumi", "implement", "/divider.xum", "-P", f"KEY={key}", "-P", f"INIT={init}",
                        "--device-data", "/part", "--pins", "/pins.json", "--seed", "1",
                        "--out", "delivery"], dest/"implement.log")
            if case in ("open", "conflict"):
                require(task.returncode == 1 and "E_IMPLEMENT" in task.stderr and
                        not (dest/"delivery").exists(), "missed "+case)
                statuses[case] = "E_IMPLEMENT"
            else:
                require(task.returncode == 0 and json.loads(task.stdout)["implementation"] == "native", name+case)
                statuses[case] = "delivered"
    save_report(args.out/"status.json", json.dumps(record, indent=2)+"\n")


def controls(args):
    cmd = inspector()
    mount(cmd, HERE.parent/"tddata/workloads.py", "workloads.py")
    for label in ("base", "all"):
        mount(cmd, args.moves/label/"td/check.pnl", label+".pnl")
    mount(cmd, args.edits/"both/td/check.pnl", "both.pnl")
    mount(cmd, args.adc, "pins.adc")
    mount(cmd, args.production/"status.json", "status.json")
    (args.out/"inputs").mkdir()
    worker(args, [*cmd, "--bind", args.out/"inputs", "/out"])


def audit(args):
    args.passes = True
    cmd = mounts(args)
    for path, target in ((HERE.parent/"tdroutes/divider/read.py", "routes.py"),
                         (args.production, "production"), (args.vendor, "vendor"),
                         (args.reference, "reference"),
                         (args.selectors/"device.toml", "sources.toml"),
                         (args.archive/"tdpads/training/model/fields.json", "pad-fields.json"),
                         (args.first, "first")):
        mount(cmd, path, target)
    worker(args, cmd)


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--out", required=True, type=Path)
    steps = cli.add_subparsers(required=True, dest="action")
    inputs = dict(join=("editable", "selectors", "pads", "pilot", "expanded"),
                  produce=("kit", "prepared"), controls=("moves", "edits", "adc", "production"),
                  audit=("archive", "production", "vendor", "extended", "reference", "selectors", "first"))
    for name, paths in inputs.items():
        sub = steps.add_parser(name)
        for path in paths:
            sub.add_argument("--"+path, type=Path, required=True)
    args = cli.parse_args()
    os.umask(0o077)
    args.out = args.out.resolve()
    args.out.mkdir()
    if hasattr(args, "production"):
        require((args.production/"revision.txt").read_text().strip() == REVISION, "production revision")
    {"join":join, "produce":produce, "controls":controls, "audit":audit}[args.action](args)


if __name__ == "__main__":
    main()
