"""Offline EG4 failure localization: reproduce, recover, then inspect against archived deliveries."""
import argparse
import json
import os
from pathlib import Path

from ....evidence import read_bytes
from ....evidence_output import save_report
from ....stage133bind.sandbox import libs
from ...td.reports import require
from ...tdclock.mesh import inspector
from ...tdpins.compare import run
from ..joint import mount
from .__main__ import HERE, INPUTS, THREE


BASE = "b8f04b7f200c143107c438f57d84cf327f44d7a753a3f26c6f08b3200cfb8757"
CASES = {"helper":("no_seed", "no_helper"), "connected":("conflict",)}


def produce(args, data):
    kit = args.kit.resolve(strict=True)
    require((kit/"revision.txt").read_text().strip() == args.revision, "Actions revision")
    save_report(args.out/"revision.txt", args.revision+"\n")
    source = args.out/"divider.xum"
    save_report(source, read_bytes(THREE, INPUTS/"divider.xum").decode())
    exe = kit/"xumi"
    shared = ["--ro-bind", exe, "/xumi", *libs([exe]), "--chdir", "/work"]
    for package, faults in CASES.items():
        device = data[package]
        root = args.out/package
        root.mkdir()
        build = run(["--bind", root, "/work", *shared, "--ro-bind", device/"device.toml", "/part/device.toml",
                     "/xumi", "device", "compile", "/part", "--out", "pack"], root/"compile.log")
        require(build.returncode == 0, "compile "+package)
        steps = ["base"]
        for name in faults:
            steps.extend([name, "after_"+name])
        for case in steps:
            dest = root/case
            dest.mkdir()
            board = case if case in ("no_seed","no_helper") else "base"
            part = ((device/"conflict.toml", "/part/device.toml") if case == "conflict"
                    else (root/"pack", "/part"))
            proc = run(["--bind", dest, "/work", *shared, "--ro-bind", *part,
                        "--ro-bind", source, "/divider.xum",
                        "--ro-bind", device/(board+".json"), "/pins.json", "/xumi", "implement",
                        "/divider.xum", "--pins", "/pins.json", "--device-data", "/part",
                        "-P", "KEY=3", "-P", "INIT=0", "--seed", "1", "--out", "delivery"],
                       dest/"implement.log")
            if case in faults:
                require(proc.returncode == 1 and proc.stderr.startswith("E_IMPLEMENT:")
                        and not (dest/"delivery").exists(), "missed fault "+case)
            else:
                require(proc.returncode == 0 and json.loads(proc.stdout)["implementation"] == "native",
                        "not delivered "+case)


def inspect(args, data, history):
    cmd = inspector()
    mount(cmd, HERE/"locations.py", "locations.py")
    mount(cmd, HERE/"faults.py", "faults.py")
    mount(cmd, args.production, "production")
    for name, faults in CASES.items():
        folder = history[name]
        require((folder/"revision.txt").read_text().strip() == BASE, "old program")
        mount(cmd, data[name]/"device.toml", name+"/device.toml")
        mount(cmd, folder/"base/delivery", name+"/reference")
        for fault in faults:
            mount(cmd, folder/fault/"implement.log", name+"/"+fault+".log")
    for name in ("no_seed","no_helper"):
        mount(cmd, data["helper"]/(name+".json"), "helper/"+name+".json")
    mount(cmd, data["connected"]/"conflict.toml", "connected/conflict.toml")
    proc = run([*cmd, "/usr/bin/python3", "-SB", "/locations.py"], args.out/"worker.log")
    save_report(args.out/"report.json", proc.stdout)
    require(proc.returncode == 0, "location audit")
    require(json.loads(proc.stdout)["passed"], "incomplete witness")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--archive", required=True, type=Path)
    cli.add_argument("--out", required=True, type=Path)
    steps = cli.add_subparsers(required=True, dest="action")
    new = steps.add_parser("produce")
    new.add_argument("--kit", required=True, type=Path)
    new.add_argument("--revision", required=True)
    steps.add_parser("inspect").add_argument("--production", required=True, type=Path)
    args = cli.parse_args()
    root = args.archive.resolve(strict=True)/"tdcarry"
    args.out = args.out.resolve()
    require(args.out.parent == root and args.out.name.startswith("helper-"), "archive isolation")
    require(os.sched_getaffinity(0) == {3}, "taskset -c 3")
    os.umask(0o077)
    args.out.mkdir()
    data = dict(helper=root/"helper-three-1/data", connected=root/"connected-9/data")
    if args.action == "produce":
        produce(args, data)
    else:
        inspect(args, data, dict(helper=root/"helper-candidate-1", connected=root/"connected-9"))


if __name__ == "__main__":
    main()
