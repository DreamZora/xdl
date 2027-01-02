"""Combine measured control settings, placed register identities and shared clock constraints."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ...evidence_output import save_report
from ...stage133bind.sandbox import libs
from ..td.reports import require
from ..tddata.__main__ import LABELS
from ..tdpins.compare import run
from .mesh import HERE, inspector
from .divider import CASES
from .fanout import REVISION

EDITS = dict.fromkeys(CASES, 0) | {"low": 1, "both": 4194305, "high": 4194304, "undo": 0}


def generate(args):
    exe = (args.kit/"xumi").resolve(strict=True)
    source = HERE/"state.xum"
    model = args.out/"model"
    native = args.out/"native"
    native.mkdir()
    public = ["--ro-bind", exe, "/xumi", *libs([exe]), "--chdir", "/work"]
    pack = run(["--bind", native, "/work", *public, "--ro-bind", model/"device.toml", "/data/device.toml",
                "/xumi", "device", "compile", "/data", "--out", "pack"], args.out/"compile.log")
    require(pack.returncode == 0, "device pack")
    for name, value in EDITS.items():
        case = name if name in CASES else "base"
        dest = native/name
        dest.mkdir()
        result = run(["--bind", dest, "/work", *public, "--ro-bind", native/"pack", "/device",
                      "--ro-bind", source, "/state.xum", "--ro-bind", model/(case+".json"), "/pins.json",
                      "/xumi", "implement", "/state.xum", "-P", f"INIT={value}",
                      "--device-data", "/device", "--pins", "/pins.json", "--seed", "1", "--out", "delivery"],
                     dest/"implement.log")
        require(result.returncode == 0 and json.loads(result.stdout)["implementation"] == "native", name)
    save_report(args.out/"revision.txt", REVISION+"\n")


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=("generate", "compare", "audit"))
    for name in ("kit", "out", "original", "stable", "controls", "clock"):
        cli.add_argument("--"+name, required=True, type=Path)
    for name in ("production", "moves", "history", "edits"):
        cli.add_argument("--"+name, type=Path)
    args = cli.parse_args()
    require((args.kit/"revision.txt").read_text().strip() == REVISION, "Actions build")
    os.umask(0o077)
    args.out = args.out.resolve()
    args.out.mkdir()
    save_report(args.out/"cases.json", json.dumps(EDITS)+"\n")
    save_report(args.out/"tables.json", json.dumps(LABELS)+"\n")
    command = [*inspector(), "--ro-bind", args.out/"cases.json", "/cases.json",
               "--ro-bind", args.out/"tables.json", "/tables.json",
               "--ro-bind", args.controls.resolve(strict=True), "/controls.json",
               "--ro-bind", (args.stable/"yadan_blink/td/check.pnl").resolve(strict=True), "/original.pnl",
               "--ro-bind", (args.original/"package/inventory/td.log").resolve(), "/package/td.log",
               "--ro-bind", (args.original/"train-7e3453f5").resolve(), "/training"]
    for name, module in dict(sites="tddata/sites", predict="tddata/predict", divider="tdclock/divider_check",
                             fanout="tdclock/fanout_check", registers="tdclock/register_check",
                             audit="tdroutes/audit", same="tdroutes/same").items():
        command.extend(["--ro-bind", HERE.parent/(module+".py"), "/"+name+".py"])
    for name in ("first", *LABELS):
        command.extend(["--ro-bind", (args.original/"labels"/name).resolve(), "/planes/"+name])
    require((args.clock/"revision.txt").read_text().strip() == REVISION, "clock revision")
    if args.action == "generate":
        (args.out/"model").mkdir()
        command.extend(["--ro-bind", (args.clock/"model").resolve(), "/clock",
                        "--bind", args.out/"model", "/model"])
    else:
        require((args.production/"revision.txt").read_text().strip() == REVISION, "native revision")
        command.extend(["--ro-bind", (args.clock/"native").resolve(), "/clock",
                        "--ro-bind", (args.production/"native").resolve(), "/native"])
        if args.action == "compare":
            (args.out/"inputs").mkdir()
            command.extend(["--bind", args.out/"inputs", "/inputs",
                            "--ro-bind", (args.history/"yadan_blink/default-1/inputs/top.adc").resolve(), "/adc"])
        else:
            command.extend(["--ro-bind", args.moves.resolve(), "/moves",
                            "--ro-bind", args.edits.resolve(), "/edits"])
    proc = run([*command, "/usr/bin/python3", "-SB", "/registers.py", args.action], args.out/"check.log")
    if proc.stdout:
        save_report(args.out/"report.json", proc.stdout)
    require(proc.returncode == 0, "register "+args.action)
    if args.action == "generate":
        generate(args)


if __name__ == "__main__":
    main()
