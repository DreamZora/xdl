"""Offline same-machine comparison against existing TD transfers. No board access."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ....evidence_output import save_report
from ....stage133bind.sandbox import libs
from ...td.reports import require
from ...tdclock.mesh import inspector
from ...tdpins.compare import run
from ...tdroutes.divider.__main__ import mounts
from ..joint import CASES, REVISION, mount
from .variants import variants

HERE = Path(__file__).resolve().parent


def prepare(args):
    folder = args.out/"data"
    folder.mkdir()
    cmd = inspector()
    mount(cmd, HERE/"prepare.py", "prepare.py")
    mount(cmd, HERE.parents[1]/"tdpads/selection.py", "literal.py")
    mount(cmd, args.original/"device.toml", "data/device.toml")
    for board in ("base", "all", "restore", "open"):
        mount(cmd, args.original/(board+".json"), "data/"+board+".json")
    result = run([*cmd, "--bind", folder, "/out", "/usr/bin/python3", "-SB", "/prepare.py"],
                 args.out/"prepare.log")
    require(result.returncode == 0, "prepare")
    save_report(args.out/"inventory.json", result.stdout)


def produce(args):
    require((args.kit/"revision.txt").read_text().strip() == REVISION, "Actions revision")
    exe = (args.kit/"xumi").resolve(strict=True)
    data = (args.prepared/"data").resolve(strict=True)
    save_report(args.out/"revision.txt", REVISION+"\n")
    tools = ["--ro-bind", exe, "/xumi", *libs([exe]), "--chdir", "/work"]
    results = {}
    for label in ("original", "three"):
        folder = args.out/label
        folder.mkdir()
        if label == "original":
            package = args.compiled.resolve(strict=True)
        else:
            pack = run(["--bind", folder, "/work", *tools,
                        "--ro-bind", data/"device.toml", "/device/device.toml",
                        "/xumi", "device", "compile", "/device", "--out", "pack"], folder/"compile.log")
            require(pack.returncode == 0, "compile")
            package = folder/"pack"
        result = results[label] = {}
        faults = {k:[3,0,k,0] for k in ("open", "missing", "stale")}
        for name, (key, init, clock, _) in (faults | CASES).items():
            dest = folder/name
            dest.mkdir()
            board = (args.original/"base.json").resolve() if clock == "stale" else data/(clock+".json")
            trial = run(["--bind", dest, "/work", *tools, "--ro-bind", package, "/part",
                         "--ro-bind", HERE/"divider.xum", "/divider.xum", "--ro-bind", board, "/pins.json",
                         "/xumi", "implement", "/divider.xum", "--pins", "/pins.json", "--device-data", "/part",
                         "-P", f"KEY={key}", "-P", f"INIT={init}", "--seed", "1", "--out", "delivery"],
                        dest/"implement.log")
            if trial.returncode:
                require(trial.returncode == 1 and not (dest/"delivery").exists(), "partial output "+name)
                result[name] = trial.stderr.split(":", 1)[0]
            else:
                require(json.loads(trial.stdout)["implementation"] == "native", "producer")
                result[name] = "delivered"
    save_report(args.out/"status.json", json.dumps(results, indent=2)+"\n")
    for name, statuses in results.items():
        require(all(statuses[k] == "delivered" for k in CASES), name)
        require(all(statuses[k] == "E_IMPLEMENT" for k in faults), name+" faults")


def compare(args):
    for folder in (args.production, args.variants, args.prior.parent):
        require((folder/"revision.txt").read_text().strip() == REVISION, "source revision")
    args.passes = True
    cmd = mounts(args)
    save_report(args.out/"cases.json", json.dumps(CASES)+"\n")
    for path, file in ((HERE/"compare.py", "compare.py"), (HERE/"prepare.py", "prepare.py"),
                       (HERE.parent/"joined.py", "joined.py"), (HERE.parent/"edit.py", "edit.py"),
                       (HERE.parents[1]/"tdpads/selection.py", "literal.py"),
                       (HERE.parents[1]/"tdroutes/divider/read.py", "routes.py"),
                       (args.archive/"tdpads/training/model/fields.json", "pad-fields.json"),
                       (args.selectors/"device.toml", "sources.toml"), (args.out/"cases.json", "cases.json"),
                       (args.prior, "prior"), (args.production, "production"), (args.variants, "variants"),
                       (args.vendor, "vendor"), (args.reference, "reference")):
        mount(cmd, path, file)
    result = run([*cmd, "/usr/bin/python3", "-SB", "/compare.py"], args.out/"compare.log")
    save_report(args.out/"report.json", result.stdout)
    require(result.returncode == 0, "comparison")


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True)
    steps = cli.add_subparsers(required=True)
    for action, fields in ((prepare, ("original",)), (produce, ("kit","prepared","compiled","original")),
                           (variants, ("kit","prepared","production")),
                           (compare, ("archive","prior","production","variants","extended","selectors",
                                      "vendor","reference"))):
        sub = steps.add_parser(action.__name__)
        sub.set_defaults(action=action)
        for name in fields:
            sub.add_argument("--"+name, type=Path, required=True)
    args = cli.parse_args()
    os.umask(0o077)
    args.out = args.out.resolve()
    args.out.mkdir()
    args.action(args)


if __name__ == "__main__":
    main()
