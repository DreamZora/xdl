"""Isolated study of the second physical consumer of the increment seed."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ....evidence_output import save_report
from ....stage133bind.sandbox import libs
from ...td.reports import require
from ...tdpins.compare import run
from ...tdroutes.divider.__main__ import mounts
from ..change import REVISION
from ..joint import CASES, mount

HERE = Path(__file__).resolve().parent


def inspect(args):
    root = args.archive/"tdcarry"
    args.passes = True
    args.extended = root/"routing-verify-1"
    cmd = mounts(args)
    mount(cmd, HERE/"helper.py", "helper.py")
    mount(cmd, HERE.parents[1]/"tdroutes/divider/read.py", "routes.py")
    mount(cmd, root/"join-1/model/expanded", "prior")
    save_report(args.out/"cases.json", json.dumps(CASES)+"\n")
    mount(cmd, args.out/"cases.json", "cases.json")
    if args.action == "prepare":
        (args.out/"data").mkdir()
        cmd.extend(["--bind", args.out/"data", "/out"])
    if args.action == "compare":
        require((args.production/"revision.txt").read_text().strip() == args.revision, "producer revision")
        mount(cmd, HERE/"compare.py", "compare.py")
        mount(cmd, HERE.parent/"edit.py", "edit.py")
        mount(cmd, root/"join-prod-1/expanded", "baseline")
        mount(cmd, root/"select-training-2/z0-0/td/design.bit", "direct.bit")
        mount(cmd, root/"select-training-2/z0-2/td/design.bit", "through.bit")
        mount(cmd, args.production, "native-dut")
        for name in CASES:
            for file in ("check.pnl", "design.bit"):
                mount(cmd, root/"join-td-1"/name/"td"/file, "vendor/"+name+"/"+file)
        if args.split:
            cmd.extend(["--setenv", "HELPER_SPLIT", "yes"])
    proc = run([*cmd, "/usr/bin/python3", "-SB", "/helper.py", args.action], args.out/"worker.log")
    if proc.stdout:
        save_report(args.out/"report.json", proc.stdout)
    require(proc.returncode == 0, "helper "+args.action)


def produce(args):
    kit = args.archive/"eg4-53278589939"
    require((kit/"revision.txt").read_text().strip() == REVISION, "Actions revision")
    exe = kit/"xumi"
    shared = ["--ro-bind", exe, "/xumi", *libs([exe]), "--chdir", "/work"]
    pins = args.archive/"tdcarry/join-1/model/expanded"
    inputs = (args.prepared/"data").resolve(strict=True)
    source = HERE.parent/"divider.xum"
    explicit = args.out/"explicit.xum"
    original = "next count = increment & keep"
    replacement = "next count = cat(slice(increment, 22, 1), !bit_at(count, 0)) & keep"
    require(source.read_text().count(original) == 1, "original source")
    save_report(explicit, source.read_text().replace(original, replacement))
    save_report(args.out/"revision.txt", REVISION+"\n")
    for file in ("device", "split"):
        root = args.out/file
        root.mkdir()
        build = run(["--bind", root, "/work", *shared, "--ro-bind", inputs/(file+".toml"), "/part/device.toml",
                     "/xumi", "device", "compile", "/part", "--out", "pack"], root/"compile.log")
        require(build.returncode == 0, "compile "+file)
    cases = {"implicit":[3,0,"base",0], "split-source":[3,0,"base",0], **CASES,
             **dict.fromkeys(("no_seed","no_helper","busy","opposed"), [3,0,"base",0])}
    statuses = {}
    for case, (key, init, pin, _) in cases.items():
        dest = args.out/case
        dest.mkdir()
        design = source if case in ("implicit", "split-source") else explicit
        part = (inputs/(case+".toml"), "/device/device.toml") if case in ("busy", "opposed") else (
            args.out/("split" if case == "split-source" else "device")/"pack", "/device")
        board = inputs/(case+".json") if case in ("no_seed","no_helper") else pins/(pin+".json")
        proc = run(["--bind", dest, "/work", *shared, "--ro-bind", *part,
                    "--ro-bind", design, "/divider.xum", "--ro-bind", board, "/pins.json",
                    "/xumi", "implement", "/divider.xum", "-P", f"KEY={key}", "-P", f"INIT={init}",
                    "--device-data", "/device", "--pins", "/pins.json", "--seed", "1", "--out", "delivery"],
                   dest/"implement.log")
        if proc.returncode:
            require(proc.returncode == 1 and "E_IMPLEMENT:" in proc.stderr and
                    not (dest/"delivery").exists(), "unexpected refusal "+case)
            statuses[case] = "E_IMPLEMENT"
        else:
            require(json.loads(proc.stdout)["implementation"] == "native", "non-native result")
            statuses[case] = "delivered"
    save_report(args.out/"status.json", json.dumps(dict(revision=REVISION, results=statuses), indent=2)+"\n")
    require(all((v == "delivered") == (k in CASES) for k,v in statuses.items()), "outcome")


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--archive", required=True, type=Path)
    cli.add_argument("--out", required=True, type=Path)
    steps = cli.add_subparsers(required=True, dest="action")
    steps.add_parser("survey")
    steps.add_parser("prepare")
    steps.add_parser("produce").add_argument("--prepared", type=Path, required=True)
    compare = steps.add_parser("compare")
    compare.add_argument("--production", required=True, type=Path)
    compare.add_argument("--revision", default=REVISION)
    compare.add_argument("--split", action="store_true")
    args = cli.parse_args()
    os.umask(0o077)
    args.archive = args.archive.resolve(strict=True)
    args.out = args.out.resolve()
    args.out.mkdir()
    if args.action == "produce":
        produce(args)
    else:
        inspect(args)


if __name__ == "__main__":
    main()
