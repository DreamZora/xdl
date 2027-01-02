"""Run the complete divider clock fanout in isolated stages, never on hardware."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ...evidence_output import save_report
from ...stage133bind.sandbox import libs
from ..td.reports import require
from ..tdpins.compare import run
from .mesh import HERE, inspector
from .fanout import REVISION

CASES = ("base", "half", "column", "two", "all", "restore")


def implement(args):
    exe = (args.kit/"xumi").resolve(strict=True)
    model = args.out/"model"
    native = args.out/"native"
    native.mkdir()
    flags = ["--ro-bind", exe, "/xumi", *libs([exe]), "--chdir", "/work"]
    pack = run(["--bind", native, "/work", *flags, "--ro-bind", model/"device.toml", "/device/device.toml",
                "/xumi", "device", "compile", "/device", "--out", "pack"], args.out/"compile.log")
    require(pack.returncode == 0, "device pack")
    for case in (*CASES, "split"):
        work = native/case
        work.mkdir()
        result = run(["--bind", work, "/work", *flags, "--ro-bind", native/"pack", "/device",
                      "--ro-bind", HERE/"divider_clocks.xum", "/divider.xum",
                      "--ro-bind", model/(case+".json"), "/pins.json",
                      "/xumi", "implement", "/divider.xum", "--device-data", "/device",
                      "--pins", "/pins.json", "--seed", "1", "--out", "delivery"], work/"implement.log")
        if case == "split":
            require(result.returncode == 1 and "E_IMPLEMENT" in result.stderr and
                    not (work/"delivery").exists(), "split tap not rejected")
        else:
            require(result.returncode == 0, "clock distribution: "+case)
    save_report(args.out/"revision.txt", REVISION+"\n")


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=("generate", "routes", "audit"))
    for option in ("kit", "out", "primary", "rest", "local", "divider"):
        cli.add_argument("--"+option, type=Path, required=True)
    for option in ("stable", "history", "production", "reference"):
        cli.add_argument("--"+option, type=Path)
    args = cli.parse_args()
    require((args.kit/"revision.txt").read_text().strip() == REVISION, "Actions build")
    os.umask(0o077)
    args.out = args.out.resolve()
    args.out.mkdir()
    command = [*inspector(), "--ro-bind", HERE/"divider_check.py", "/divider.py",
               "--ro-bind", HERE/"fanout_check.py", "/fanout.py",
               "--ro-bind", HERE.parent/"tdroutes/same.py", "/same.py",
               "--ro-bind", HERE.parent/"tdroutes/audit.py", "/audit.py"]
    inputs = {"x2y3": (args.primary, "pair"), "x2y2": (args.local, "x2y2"),
              "x3y2": (args.rest, "x3y2-12"), **{k: (args.divider, k) for k in ("x3y1","x3y3","x15y8")}}
    for tile, (root, key) in inputs.items():
        for mask in range(4):
            for name in ("design.bit", "check.pnl"):
                source = (root/f"{key}-{mask}"/"td"/name).resolve(strict=True)
                command.extend(["--ro-bind", source, f"/samples/{tile}/{mask}/{name}"])
    if args.action == "generate":
        (args.out/"model").mkdir()
        command.extend(["--bind", args.out/"model", "/model",
                        "--ro-bind", HERE.parent/"tddata/window.toml", "/window.toml"])
    else:
        require((args.production/"revision.txt").read_text().strip() == REVISION, "native revision")
        command.extend(["--ro-bind", (args.stable/"yadan_blink/td/check.pnl").resolve(), "/original.pnl",
                        "--ro-bind", (args.production/"native").resolve(), "/native"])
        if args.action == "routes":
            (args.out/"inputs").mkdir()
            command.extend(["--bind", args.out/"inputs", "/inputs",
                            "--ro-bind", (args.history/"yadan_blink/default-1/inputs/top.adc").resolve(), "/adc"])
        else:
            command.extend(["--ro-bind", (args.stable/"yadan_blink/td/design.bit").resolve(), "/original.bit",
                            "--ro-bind", args.reference.resolve(strict=True), "/reference"])
    result = run([*command, "/usr/bin/python3", "-SB", "/divider.py", args.action], args.out/"check.log")
    if result.stdout:
        save_report(args.out/"report.json", result.stdout)
    require(result.returncode == 0, "divider "+args.action)
    if args.action == "generate":
        implement(args)


if __name__ == "__main__":
    main()
