"""Validate edge routing only in the authorized offline TD workspace."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ....evidence_output import save_report
from ....stage133bind.sandbox import libs
from ...td.reports import require
from ...tdpins.compare import run
from ...tddata import boards
from ...tdcarry.change import REVISION
from ..divider.__main__ import mounts

HERE = Path(__file__).resolve().parent
TRAIN = (("serial-78ce7a43", boards.SERIAL), ("switches-b1f8e2f2", boards.SWITCHES),
         ("selectors-7aa78a44", boards.SELECTORS), ("boundary-730dd1cb", boards.BOUNDARY))
TEST = (("routing-c12d9068", boards.ROUTING), ("ownership-99b982b4", boards.OWNERSHIP),
        ("special-28e455b1", boards.SPECIAL))


def produce(args):
    kit = args.archive/"eg4-53278589939"
    require((kit/"revision.txt").read_text().strip() == REVISION, "Actions revision")
    exe = kit/"xumi"
    tool = ["--ro-bind", exe, "/xumi", *libs([exe]), "--chdir", "/work"]
    part = (args.prepared/"private").resolve(strict=True)
    pins = args.archive/"tdcarry/model-1/model/divider"
    save_report(args.out/"revision.txt", REVISION+"\n")
    build = run(["--bind", args.out, "/work", *tool, "--ro-bind", part/"device.toml", "/data/device.toml",
                 "/xumi", "device", "compile", "/data", "--out", "compiled"], args.out/"compile.log")
    require(build.returncode == 0, "combination")
    statuses = {}
    for name in ("base", "all", "open", "conflict", "restore"):
        folder = args.out/name
        folder.mkdir()
        package = (part/"clash.toml", "/data/device.toml") if name == "conflict" else (args.out/"compiled", "/data")
        board = part/"disconnect.json" if name == "open" else pins/(("base" if name == "conflict" else name)+".json")
        result = run(["--bind", folder, "/work", *tool, "--ro-bind", *package,
                      "--ro-bind", HERE.parents[1]/"tdcarry/divider.xum", "/divider.xum",
                      "--ro-bind", board, "/pins.json", "/xumi", "implement", "/divider.xum",
                      "--device-data", "/data", "--pins", "/pins.json", "--seed", "1", "--out", "delivery"],
                     folder/"implement.log")
        if name in ("open", "conflict"):
            require(result.returncode == 1 and "E_IMPLEMENT" in result.stderr and
                    not (folder/"delivery").exists(), "missed "+name)
            statuses[name] = "E_IMPLEMENT"
        else:
            require(result.returncode == 0 and json.loads(result.stdout)["implementation"] == "native", name)
            statuses[name] = "delivered"
    save_report(args.out/"report.json", json.dumps(dict(revision=REVISION, cases=statuses),indent=2)+"\n")


def main():
    cli = ArgumentParser(description=__doc__)
    for option in ("out", "archive"):
        cli.add_argument("--"+option, type=Path, required=True)
    sub = cli.add_subparsers(required=True, dest="action")
    for action, options in (("survey", []), ("learn", []), ("codes", []), ("check", ["codes"]),
                            ("prepare", ["codes", "review"]), ("produce", ["prepared"]),
                            ("compare", ["production", "prepared"])):
        command = sub.add_parser(action)
        for option in options:
            command.add_argument("--"+option, type=Path, required=True)
    args = cli.parse_args()
    os.umask(0o077)
    args.archive = args.archive.resolve(strict=True)
    args.out = args.out.resolve()
    args.out.mkdir()
    if args.action == "produce":
        return produce(args)
    args.extended = args.archive/"tdcarry/routing-verify-1"
    args.passes = True
    command = mounts(args)

    def mount(path, dest):
        command.extend(["--ro-bind", path.resolve(strict=True), "/"+dest])

    mount(HERE/"probe.py", "probe.py")
    mount(HERE/"edge.py", "edge.py")
    mount(HERE.parent/"columns.py", "columns.py")
    mount(HERE.parent/"divider/read.py", "routes.py")
    for tag, batch in (("extra", TRAIN), ("challenge", TEST)):
        if args.action not in ("learn","codes","check","survey"):
            continue
        if args.action in ("learn","codes") and tag == "challenge" or args.action == "check" and tag == "extra":
            continue
        for folder, cases in batch:
            for case in cases:
                top = args.original/folder/case/"td"
                mount(top/"design.pnl", tag+"/"+case)
                if args.action != "survey":
                    mount(top/"design.bit", "images/"+case)
    if args.action == "check":
        mount(args.codes/"private/fields.json", "candidates.json")
    if args.action == "prepare":
        for design in ("runtime-41","timing-1"):
            root = args.original/"reserve-7c96323e/hand_blink"/design/"td"
            for fname in ("design.pnl","design.bit"):
                mount(root/fname, "hand/"+design+"/"+fname)
        for case, folder in (("training", args.codes), ("review", args.review)):
            mount(folder/"private/detail.json", "edge/"+case+".json")
    if args.action == "compare":
        require((args.production/"revision.txt").read_text().strip() == REVISION, "native revision")
        mount(args.production, "native")
        mount(args.prepared/"private/extra.json", "extra.json")
        mount(args.archive/"tdcarry/routing-extended-native-1", "prior")
        for name in ("base","all","restore"):
            root = args.archive/"tdroutes/divider-td-1"/name/"td"
            for fname in ("design.bit","check.pnl"):
                mount(root/fname, "vendor/"+name+"/"+fname)
    private = args.out/"private"
    private.mkdir()
    command.extend(["--bind", private, "/out"])
    result = run([*command, "/usr/bin/python3", "-SB", "/probe.py", args.action], args.out/"diagnostics.log")
    save_report(args.out/"report.json", result.stdout)
    require(result.returncode == 0, args.action)


if __name__ == "__main__":
    main()
