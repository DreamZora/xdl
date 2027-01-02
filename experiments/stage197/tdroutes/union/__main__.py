"""Combine measured divider route evidence; never give the native producer a reference design."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path
import subprocess

from ....evidence_output import save_report
from ....stage133bind.sandbox import libs
from ...td.__main__ import BOX
from ...td.reports import require
from ...tdcarry.joint import CASES, REVISION, mount
from ...tdpins.compare import run
from ..divider.__main__ import mounts

HERE = Path(__file__).resolve().parent
CARRY = HERE.parents[1]/"tdcarry"


def worker(args):
    a = args.archive
    p = a/"tdcarry"
    args.passes = True
    args.extended = p/"routing-verify-1"
    cmd = mounts(args)
    mount(cmd, HERE.parent/"divider/read.py", "routes.py")
    mount(cmd, HERE/"combine.py", "combine.py")
    mount(cmd, p/"join-1/model/expanded/device.toml", "prior.toml")
    if args.action != "survey":
        for path, target in ((HERE.parent/"alias/witness.py", "witness.py"),
                             (HERE.parent/"divider/targeted.py", "targeted.py"),
                             (HERE/"decode.py", "decode.py"),
                             (args.aliases, "aliases.json"), (args.edge, "edge.json")):
            mount(cmd, path, target)
        if args.turns:
            mount(cmd, args.turns, "turns.json")
        if args.targeted:
            mount(cmd, args.targeted, "targeted.json")
    if args.action in ("detour", "compare"):
        mount(cmd, HERE/"detour.py", "detour.py")
        mount(cmd, p/"join-plans-2/inputs", "reference")
        mount(cmd, args.prepared/"data/device.toml", "union.toml")
        mount(cmd, p/"join-1/model/expanded/base.json", "board.json")
    if args.action == "compare":
        for path, target in ((HERE/"check.py", "union_check.py"), (CARRY/"edit.py", "edit.py"),
                             (args.production, "production"), (args.vendor/"switch", "switched"),
                             (p/"join-td-1", "vendor"), (args.baseline, "original")):
            mount(cmd, path, target)
    if args.action == "verify":
        save_report(args.out/"cases.json", json.dumps(CASES)+"\n")
        if args.compare_prior:
            mount(cmd, args.compare_prior, "earlier_union")
        for path, target in ((HERE/"check.py", "union_check.py"),
                             (CARRY/"edit.py", "edit.py"), (args.out/"cases.json", "cases.json"),
                             (args.production, "production"), (p/"join-td-1", "vendor"),
                             (p/"join-plans-2/inputs", "reference"),
                             (p/"select-cal-3/model/divider/device.toml", "sources.toml"),
                             (a/"tdpads/training/model/fields.json", "pad-fields.json"),
                             (p/"produce-1/divider/base/delivery", "first"),
                             (p/"join-prod-1/expanded", "previous")):
            mount(cmd, path, target)
    (args.out/"data").mkdir()
    # Two graph walks and 14 exhaustive state replays. Keep this read-only
    # timeout distinct from the original per-invocation producer budget.
    command = [*BOX, *cmd, "--bind", args.out/"data", "/out",
               "/usr/bin/python3", "-SB", "/combine.py", args.action]
    result = subprocess.run(command, stdin=subprocess.DEVNULL, env={"PATH":"/usr/bin:/bin"},
                            timeout=600, text=True, capture_output=True)
    save_report(args.out/"worker.log", result.stderr)
    save_report(args.out/"report.json", result.stdout)
    require(result.returncode == 0, args.action)


def produce(args):
    kit = args.archive/"eg4-53278589939"
    require((kit/"revision.txt").read_text().strip() == REVISION, "Actions build")
    exe = kit/"xumi"
    tools = ["--ro-bind", exe, "/xumi", *libs([exe]), "--chdir", "/work"]
    original = args.archive/"tdcarry/join-1/model/expanded"
    part = (args.prepared/"data").resolve(strict=True)
    out = args.out
    save_report(out/"revision.txt", REVISION+"\n")
    built = run(["--bind", out, "/work", *tools, "--ro-bind", part/"device.toml", "/part/device.toml",
                 "/xumi", "device", "compile", "/part", "--out", "compiled"], out/"compile.log")
    require(built.returncode == 0, "compiled graph")
    statuses = {}
    if args.action == "reroute":
        tests = {"blocked"}
        cases = {tag:[3,0,tag,0] for tag in ("base","switch","blocked","restore")}
    else:
        tests = ("open", "conflict", "busy")
        cases = {tag:[3,0,"open" if tag == "open" else "base",0] for tag in tests} | CASES
    for name, (key, init, clock, _) in cases.items():
        folder = out/name
        folder.mkdir()
        package = (part/(name+".toml"), "/part/device.toml") if name in ("conflict","busy") else (
            out/"compiled", "/part")
        board = (part if name in ("open","switch","blocked") else original)/(clock+".json")
        result = run(["--bind", folder, "/work", *tools, "--ro-bind", *package,
                      "--ro-bind", CARRY/"divider.xum", "/divider.xum",
                      "--ro-bind", board, "/pins.json",
                      "/xumi", "implement", "/divider.xum", "-P", f"KEY={key}", "-P", f"INIT={init}",
                      "--device-data", "/part", "--pins", "/pins.json", "--seed", "1",
                      "--out", "delivery"], folder/"implement.log")
        if name in tests:
            require(result.returncode == 1 and "E_IMPLEMENT" in result.stderr and
                    not (folder/"delivery").exists(), "missing rejection "+name)
            statuses[name] = "E_IMPLEMENT"
        else:
            require(result.returncode == 0 and json.loads(result.stdout)["implementation"] == "native", name)
            statuses[name] = "delivered"
    save_report(out/"status.json", json.dumps(statuses, indent=2)+"\n")


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--archive", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    subs = cli.add_subparsers(required=True, dest="action")
    subs.add_parser("survey")
    for name in ("prepare", "verify", "detour", "compare"):
        step = subs.add_parser(name)
        for flag in ("edge", "aliases", "turns", "targeted"):
            step.add_argument("--"+flag, type=Path, required=flag in ("edge", "aliases"))
        if name == "verify":
            step.add_argument("--production", type=Path, required=True)
            step.add_argument("--compare-prior", type=Path, help="first 88-pin native transfers")
        if name in ("detour","compare"):
            step.add_argument("--prepared", type=Path, required=True)
        if name == "compare":
            for flag in ("production","vendor","baseline"):
                step.add_argument("--"+flag, type=Path, required=True)
    subs.add_parser("produce").add_argument("--prepared", type=Path, required=True)
    subs.add_parser("reroute").add_argument("--prepared", type=Path, required=True)
    args = cli.parse_args()
    args.archive = args.archive.resolve(strict=True)
    args.out = args.out.resolve()
    os.umask(0o077)
    args.out.mkdir()
    if args.action in ("produce","reroute"):
        produce(args)
    else:
        worker(args)


if __name__ == "__main__":
    main()
