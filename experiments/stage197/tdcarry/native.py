"""Local, offline TD comparison only. Generate from calibration without target bytes."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ...evidence_output import save_report
from ...stage133bind.sandbox import libs
from ..td.reports import require
from ..tdclock.fanout import REVISION as STATE_REVISION
from ..tdclock.registers import EDITS
from ..tdpins.compare import run
from .replay import calibration

HERE = Path(__file__).resolve().parent
REVISION = "103156963ea85acaf46eb492008dd5d15bc0d395166e5f54ef0b8e1a93efcf0f"


def models(args):
    out = args.out/"model"
    out.mkdir()
    proc = run([*calibration(args), "--ro-bind", HERE/"model.py", "/model.py",
                "--ro-bind", (args.state/"model").resolve(), "/state", "--bind", out, "/model",
                "/usr/bin/python3", "-SB", "/model.py"], args.out/"calibration.log")
    require(proc.returncode == 0, "calibration")
    save_report(args.out/"inventory.json", proc.stdout)


def produce(args, designs=("increment", "divider")):
    exe = (args.kit/"xumi").resolve(strict=True)
    shared = ["--ro-bind", exe, "/xumi", *libs([exe]), "--chdir", "/work"]
    save_report(args.out/"revision.txt", REVISION+"\n")
    for name in designs:
        part = (args.models/"model"/name).resolve(strict=True)
        root = args.out/name
        root.mkdir()
        built = run(["--bind", root, "/work", *shared, "--ro-bind", part/"device.toml", "/data/device.toml",
                     "/xumi", "device", "compile", "/data", "--out", "pack"], root/"compile.log")
        require(built.returncode == 0, name+" device")
        for case, value in (EDITS if name == "divider" else {"base": 0}).items():
            folder = root/case
            folder.mkdir()
            pins = case if case in ("half", "column", "two", "all", "restore") else "base"
            params = ["-P", f"INIT={value}"] if name == "divider" else []
            proc = run(["--bind", folder, "/work", *shared, "--ro-bind", root/"pack", "/device",
                        "--ro-bind", HERE/(name+".xum"), "/top.xum",
                        "--ro-bind", part/(pins+".json"), "/pins.json",
                        "/xumi", "implement", "/top.xum", *params, "--device-data", "/device",
                        "--pins", "/pins.json", "--seed", "1", "--out", "delivery"], folder/"implement.log")
            require(proc.returncode == 0 and json.loads(proc.stdout)["implementation"] == "native", name+" "+case)


def audit(args):
    require((args.production/"revision.txt").read_text().strip() == REVISION, "production revision")
    command = calibration(args)
    save_report(args.out/"cases.json", json.dumps(EDITS)+"\n")
    for path, label in ((HERE/"audit.py", "/audit.py"), (HERE.parent/"tdclock/fanout_check.py", "/fanout.py"),
                        (args.out/"cases.json", "/cases.json"), (args.production, "/native"),
                        (args.state/"native", "/control"), (args.moves, "/moves"), (args.edits, "/edits")):
        command.extend(["--ro-bind", path.resolve(strict=True), label])
    proc = run([*command, "/usr/bin/python3", "-SB", "/audit.py"], args.out/"audit.log")
    save_report(args.out/"report.json", proc.stdout)
    require(proc.returncode == 0, "independent comparison")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    steps = parser.add_subparsers(required=True)
    inputs = ("original", "fields", "hand", "state")
    for function, paths in ((models, inputs), (produce, ("kit", "models")),
                            (audit, (*inputs, "production", "moves", "edits"))):
        step = steps.add_parser(function.__name__)
        step.set_defaults(action=function)
        for name in paths:
            step.add_argument("--"+name, type=Path, required=True)
    args = parser.parse_args()
    if hasattr(args, "kit"):
        require((args.kit/"revision.txt").read_text().strip() == REVISION, "Actions binary")
    if hasattr(args, "state"):
        require((args.state/"revision.txt").read_text().strip() == STATE_REVISION, "register controls")
    os.umask(0o077)
    args.out = args.out.resolve()
    args.out.mkdir()
    args.action(args)


if __name__ == "__main__":
    main()
