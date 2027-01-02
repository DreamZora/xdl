"""Keep preparation, native generation and comparison in separate offline namespaces."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ...evidence_output import save_report
from ...stage133bind.sandbox import libs
from ..td.reports import require
from ..tdpins.compare import run
from .native import HERE, REVISION as BASELINE
from .replay import calibration

EXACT = "ff3082ec262ae83e0a6f2df2bba10a59290a2d1892fbdb5ea4fcdca13d972340"
RESERVED = "40bc903a3487adec105a8771c5a7de1c49c71ce5308b368967a8efcdc4ec757d"
REVISION = "d1bfd340b15ad125eb5839a5dc7c19a94eb9c9af30af8b0e79e520d569beb5aa"


def generate(args):
    program = (args.kit/"xumi").resolve(strict=True)
    revision = (args.kit/"revision.txt").read_text().strip()
    require(revision in (BASELINE, EXACT, RESERVED, REVISION), "Actions build")
    save_report(args.out/"revision.txt", revision+"\n")
    command = [*calibration(args), "--ro-bind", HERE/"model.py", "/model.py",
               "--ro-bind", HERE/"edit.py", "/edit.py", "--ro-bind", args.part.resolve(), "/before",
               "--bind", args.out/"model", "/model", "/usr/bin/python3", "-SB", "/edit.py", "prepare"]
    (args.out/"model").mkdir()
    trained = run(command, args.out/"training.log")
    require(trained.returncode == 0, "physical rows")
    save_report(args.out/"inventory.json", trained.stdout)
    tools = ["--ro-bind", program, "/xumi", *libs([program]), "--chdir", "/work"]
    for model in ("normal", "reversed"):
        root = args.out/(model+"-pack")
        root.mkdir()
        proc = run(["--bind", root, "/work", *tools,
                    "--ro-bind", args.out/"model"/(model+".toml"), "/device/device.toml",
                    "/xumi", "device", "compile", "/device", "--out", "pack"], root/"compile.log")
        require(proc.returncode == 0, "compilation")
    source = HERE/"divider.xum"
    unchecked = args.out/"unchecked.xum"
    save_report(unchecked, source.read_text().replace(" where KEY <= 3", ""))
    for case, key in (("base", 3), ("zero", 0), ("two", 2), ("one", 1),
                      ("outside", 4), ("unchecked", 4), ("reversed", 1), ("restore", 3)):
        root = args.out/case
        root.mkdir()
        pack = args.out/("reversed-pack" if case == "reversed" else "normal-pack")/"pack"
        result = run(["--bind", root, "/work", *tools, "--ro-bind", pack, "/device",
                      "--ro-bind", unchecked if case == "unchecked" else source, "/divider.xum",
                      "--ro-bind", (args.part/"base.json").resolve(), "/pins.json",
                      "/xumi", "implement", "/divider.xum", "-P", f"KEY={key}", "--device-data", "/device",
                      "--pins", "/pins.json", "--seed", "1", "--out", "delivery"], root/"implement.log")
        if case == "outside":
            require(result.returncode == 1 and "E_CONSTRAINT" in result.stderr
                    and not (root/"delivery").exists(), "missing design guard")
            save_report(args.out/"rejected.json", json.dumps(dict(key=key, diagnostic="E_CONSTRAINT"))+"\n")
        else:
            require(result.returncode == 0 and json.loads(result.stdout)["implementation"] == "native", case)


def compare(args):
    require((args.production/"revision.txt").read_text().strip() == REVISION, "wrong binary")
    command = calibration(args)
    for path, label in ((HERE/"audit.py", "/audit.py"), (HERE.parent/"tdclock/fanout_check.py", "/fanout.py"),
                        (HERE/"edit.py", "/edit.py"), (args.production, "/native"), (args.first, "/first"),
                        (args.stable/"check.pnl", "/original.pnl")):
        command.extend(["--ro-bind", path.resolve(strict=True), label])
    if args.vendor:
        command.extend(["--ro-bind", args.vendor.resolve(strict=True), "/vendor"])
    else:
        (args.out/"inputs").mkdir()
        command.extend(["--bind", args.out/"inputs", "/inputs", "--ro-bind", args.adc.resolve(), "/adc"])
    result = run([*command, "/usr/bin/python3", "-SB", "/edit.py", "check"], args.out/"check.log")
    save_report(args.out/"report.json", result.stdout)
    require(result.returncode == 0, "comparison")


def main():
    cli = ArgumentParser(description=__doc__)
    for name in ("out", "original", "hand", "fields"):
        cli.add_argument("--"+name, type=Path, required=True)
    commands = cli.add_subparsers(required=True)
    production = commands.add_parser("generate")
    production.set_defaults(action=generate)
    for name in ("kit", "part"):
        production.add_argument("--"+name, type=Path, required=True)
    check = commands.add_parser("compare")
    check.set_defaults(action=compare)
    for name in ("production", "stable", "first"):
        check.add_argument("--"+name, type=Path, required=True)
    data = check.add_mutually_exclusive_group(required=True)
    data.add_argument("--adc", type=Path)
    data.add_argument("--vendor", type=Path)
    args = cli.parse_args()
    os.umask(0o077)
    args.out = args.out.resolve()
    args.out.mkdir()
    args.action(args)


if __name__ == "__main__":
    main()
