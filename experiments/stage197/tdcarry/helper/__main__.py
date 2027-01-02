"""Isolated study of the second physical consumer of the increment seed."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ....evidence import read_bytes
from ....evidence_output import save_report
from ....stage133bind.sandbox import libs
from ...td.reports import require
from ...tdclock.mesh import inspector
from ...tdpins.compare import run
from ...tdroutes.divider.__main__ import mounts
from ..change import REVISION
from ..joint import CASES, mount

HERE = Path(__file__).resolve().parent
THREE = "0c3d74c256aabbbf071543c68641f40e3541c289cb56564b1f4bfe0307822a57"
INPUTS = Path("experiments/stage197/tdcarry/pins_only")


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
            require(args.explicit and (args.explicit/"revision.txt").read_text().strip() == REVISION,
                    "explicit baseline")
            mount(cmd, args.explicit, "explicit")
            cmd.extend(["--setenv", "HELPER_SPLIT", "yes"])
    proc = run([*cmd, "/usr/bin/python3", "-SB", "/helper.py", args.action], args.out/"worker.log")
    if proc.stdout:
        save_report(args.out/"report.json", proc.stdout)
    require(proc.returncode == 0, "helper "+args.action)


def three(args):
    """Reuse the pinned tap-removal experiment on the two-input carry stage."""
    inputs = args.prepared/"data"
    data = args.out/"data"
    data.mkdir()
    for name in ("prepare.py", "divider.xum"):
        save_report(args.out/name, read_bytes(THREE, INPUTS/name).decode())
    command = inspector()
    mount(command, args.out/"prepare.py", "prepare.py")
    mount(command, HERE/"three.py", "three.py")
    mount(command, HERE.parents[1]/"tdpads/selection.py", "selection.py")
    mount(command, inputs/"split.toml", "data/device.toml")
    for board in ("base", "all", "restore", "open"):
        mount(command, args.archive/"tdcarry/join-1/model/expanded"/(board+".json"), "data/"+board+".json")
    for board in ("no_seed", "no_helper"):
        mount(command, inputs/(board+".json"), "data/"+board+".json")
    proc = run([*command, "--bind", data, "/out", "/usr/bin/python3", "-SB", "/three.py"],
               args.out/"prepare.log")
    require(proc.returncode == 0, "three-pad graph")
    save_report(args.out/"inventory.json", proc.stdout)


def produce(args):
    split = args.action == "split"
    kit = args.kit.resolve(strict=True) if split else args.archive/"eg4-53278589939"
    revision = args.revision if split else REVISION
    require((kit/"revision.txt").read_text().strip() == revision, "Actions revision")
    exe = kit/"xumi"
    shared = ["--ro-bind", exe, "/xumi", *libs([exe]), "--chdir", "/work"]
    inputs = (args.prepared/"data").resolve(strict=True)
    cases = dict(CASES)
    if split:
        pins = inputs
        source = args.prepared.resolve(strict=True)/"divider.xum"
        require(source.read_bytes() == read_bytes(THREE, INPUTS/"divider.xum"), "changed source")
    else:
        pins = args.archive/"tdcarry/join-1/model/expanded"
        source = HERE.parent/"divider.xum"
        explicit = args.out/"explicit.xum"
        original = "next count = increment & keep"
        replacement = "next count = cat(slice(increment, 22, 1), !bit_at(count, 0)) & keep"
        require(source.read_text().count(original) == 1, "original source")
        save_report(explicit, source.read_text().replace(original, replacement))
        cases = dict.fromkeys(("implicit","split-source"), CASES["base"]) | cases
    save_report(args.out/"revision.txt", revision+"\n")
    for file in (("device",) if split else ("device", "split")):
        root = args.out/file
        root.mkdir()
        build = run(["--bind", root, "/work", *shared, "--ro-bind", inputs/(file+".toml"), "/part/device.toml",
                     "/xumi", "device", "compile", "/part", "--out", "pack"], root/"compile.log")
        require(build.returncode == 0, "compile "+file)
    cases.update(dict.fromkeys(("no_seed","no_helper","busy","opposed"), CASES["base"]))
    if split and revision == REVISION:
        cases = {"original":CASES["base"]}
    statuses = {}
    for case, (key, init, pin, _) in cases.items():
        dest = args.out/case
        dest.mkdir()
        design = source if split or case in ("implicit", "split-source") else explicit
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
    save_report(args.out/"status.json", json.dumps(dict(revision=revision, results=statuses), indent=2)+"\n")
    require(all((v == "delivered") == (k in CASES) for k,v in statuses.items()), "outcome")


def faults(args):
    cmd = inspector()
    mount(cmd, HERE/"faults.py", "faults.py")
    for name in ("device.toml", "base.json", "no_seed.json", "no_helper.json"):
        mount(cmd, args.prepared/"data"/name, "data/"+name)
    for name in ("no_seed", "no_helper", "busy", "opposed"):
        mount(cmd, args.production/name/"implement.log", name+".log")
    proc = run([*cmd, "/usr/bin/python3", "-SB", "/faults.py"], args.out/"worker.log")
    require(proc.returncode == 0, "fault separation")
    save_report(args.out/"report.json", proc.stdout)


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--archive", required=True, type=Path)
    cli.add_argument("--out", required=True, type=Path)
    steps = cli.add_subparsers(required=True, dest="action")
    steps.add_parser("survey")
    steps.add_parser("prepare")
    for name in ("produce", "three", "split"):
        step = steps.add_parser(name)
        step.add_argument("--prepared", type=Path, required=True)
        if name == "split":
            step.add_argument("--kit", type=Path, required=True)
            step.add_argument("--revision", required=True)
    faults_step = steps.add_parser("faults")
    faults_step.add_argument("--prepared", type=Path, required=True)
    faults_step.add_argument("--production", type=Path, required=True)
    compare = steps.add_parser("compare")
    compare.add_argument("--production", required=True, type=Path)
    compare.add_argument("--revision", default=REVISION)
    compare.add_argument("--split", action="store_true")
    compare.add_argument("--explicit", type=Path)
    args = cli.parse_args()
    os.umask(0o077)
    args.archive = args.archive.resolve(strict=True)
    args.out = args.out.resolve()
    args.out.mkdir()
    if args.action == "three":
        three(args)
    elif args.action == "faults":
        faults(args)
    elif args.action in ("produce", "split"):
        produce(args)
    else:
        inspect(args)


if __name__ == "__main__":
    main()
