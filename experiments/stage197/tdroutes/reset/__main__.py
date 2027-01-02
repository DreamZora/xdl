"""Offline reset routing and bit comparison against licensed TD user data."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ....evidence_output import save_report
from ....stage133bind.sandbox import libs
from ...td.reports import require
from ...tdpins.compare import run
from ...tdcarry.joint import CASES, mount
from ...tdcarry.change import REVISION
from ...tdroutes.divider.__main__ import mounts
from ...tddata.boards import BOUNDARY, FRESH, OTHERS, OWNERSHIP, RESERVE, ROUTING, SPECIAL, SWITCHES

HERE = Path(__file__).resolve().parent


def produce(args):
    kit = (args.archive/"eg4-53278589939").resolve(strict=True)
    require((kit/"revision.txt").read_text().strip() == REVISION, "Actions revision")
    program = kit/"xumi"
    source = HERE.parents[1]/"tdcarry/divider.xum"
    save_report(args.out/"revision.txt", REVISION+"\n")
    folder = (args.prepared/"data").resolve(strict=True)
    tools = ["--ro-bind", program, "/xumi", *libs([program]), "--chdir", "/work"]
    task = run(["--bind", args.out, "/work", *tools, "--ro-bind", folder/"device.toml", "/part/device.toml",
                "/xumi", "device", "compile", "/part", "--out", "pack"], args.out/"compile.log")
    require(task.returncode == 0, "device compilation")
    statuses = {}
    bad = {"cut":[3,0,"cut",0], "leaf":[3,0,"leaf",0], "conflict":[3,0,"base",0]}
    variants = dict(CASES)
    restore = variants.pop("restore")
    for case, (key, init, clock, _) in (variants | bad | {"restore":restore}).items():
        dest = args.out/case
        dest.mkdir()
        package = ((folder/"conflict.toml", "/part/device.toml") if case == "conflict"
                   else (args.out/"pack", "/part"))
        task = run(["--bind", dest, "/work", *tools, "--ro-bind", *package,
                    "--ro-bind", source, "/divider.xum", "--ro-bind", folder/(clock+".json"), "/pins.json",
                    "/xumi", "implement", "/divider.xum", "-P", f"KEY={key}", "-P", f"INIT={init}",
                    "--device-data", "/part", "--pins", "/pins.json", "--seed", "1", "--out", "delivery"],
                   dest/"implement.log")
        if case in bad:
            require(task.returncode == 1 and "E_IMPLEMENT" in task.stderr and not (dest/"delivery").exists(),
                    "unexpected fault response: "+case)
            statuses[case] = "E_IMPLEMENT"
        else:
            require(task.returncode == 0 and json.loads(task.stdout)["implementation"] == "native", case)
            statuses[case] = "delivered"
    save_report(args.out/"status.json", json.dumps(statuses, indent=2)+"\n")


def inspect(args):
    args.extended = args.archive/"tdcarry/routing-verify-1"
    args.passes = True
    command = mounts(args)
    mount(command, HERE/"sr.py", "sr.py")
    mount(command, args.archive/"tdcarry/join-1/model/expanded", "part")
    mount(command, args.archive/"tdroutes/special-cal-28e455b1/model/alignment.json", "alignment.json")
    if args.action in ("train", "verify", "keytrain", "keyverify"):
        mount(command, HERE/"corner.py", "corner.py")
        groups = (("others-eede0e55", OTHERS), ("reserve-7c96323e", RESERVE),
                  ("switches-b1f8e2f2", SWITCHES), ("fresh-8c07a164", FRESH),
                  ("boundary-730dd1cb", BOUNDARY), ("routing-c12d9068", ROUTING),
                  ("ownership-99b982b4", OWNERSHIP), ("special-28e455b1", SPECIAL))
        for i, (folder, cases) in enumerate(groups):
            for case in cases:
                design, label = case.split("/")
                if design == "yadan_monitor" or i < 3 and design == "hand_blink" and not label.endswith(("-41","-11")):
                    continue
                if i < 3 and design == "yadan_blink" and label.endswith("-1"):
                    continue
                if (design == "hand_blink" and i < 3) != args.action.endswith("train"):
                    continue
                sample = args.original/folder/case/"td"
                for ext in ("pnl", "bit"):
                    mount(command, sample/("design."+ext), f"observations/{case}.{ext}")
    if args.action.endswith("verify"):
        mount(command, args.candidate/"data/turn.json", "turn.json")
    if args.action in ("plan", "read"):
        mount(command, args.candidate/"data/turn.json", "turn.json")
        mount(command, HERE/"route.py", "route.py")
        if args.key:
            mount(command, args.key/"data/turn.json", "key.json")
        if args.edge:
            mount(command, args.edge, "edge.json")
    if args.action == "read":
        require((args.production/"revision.txt").read_text().strip() == REVISION, "production revision")
        save_report(args.out/"cases.json", json.dumps(CASES)+"\n")
        for file in ("compare", "events"):
            mount(command, HERE/(file+".py"), file+".py")
        mount(command, args.out/"cases.json", "cases.json")
        mount(command, args.production, "native")
        mount(command, args.archive/"tdcarry/join-prod-1/expanded", "prior")
        for name in CASES:
            for file in ("check.pnl", "design.bit"):
                mount(command, args.archive/"tdcarry/join-td-1"/name/"td"/file, f"td/{name}/{file}")
    directory = args.out/"data"
    directory.mkdir()
    proc = run([*command, "--bind", directory, "/out", "/usr/bin/python3", "-SB", "/sr.py", args.action],
               args.out/"worker.log")
    save_report(args.out/"report.json", proc.stdout)
    require(proc.returncode == 0, args.action)


def main():
    cli = ArgumentParser(description=__doc__)
    for name in ("archive", "out"):
        cli.add_argument("--"+name, required=True, type=Path)
    steps = cli.add_subparsers(dest="action", required=True)
    for name in ("inspect","train","keytrain"):
        steps.add_parser(name)
    for name in ("verify","keyverify","plan","read"):
        step = steps.add_parser(name)
        step.add_argument("--candidate", required=True, type=Path)
        if name in ("plan","read"):
            step.add_argument("--key", type=Path)
            step.add_argument("--edge", type=Path)
        if name == "read":
            step.add_argument("--production", required=True, type=Path)
    steps.add_parser("produce").add_argument("--prepared", required=True, type=Path)
    args = cli.parse_args()
    os.umask(0o077)
    args.out = args.out.resolve()
    args.out.mkdir()
    if args.action == "produce":
        produce(args)
    else:
        inspect(args)


if __name__ == "__main__":
    main()
