"""Run the local EG4 constant-input comparison; no TD installation or board is mounted."""
from argparse import ArgumentParser
import json
import os
import subprocess
from pathlib import Path

from ....evidence_output import save_report
from ....stage133bind.sandbox import libs
from ...td.reports import require
from ...td.__main__ import BOX
from ...tdcarry.change import REVISION
from ...tdcarry.joint import CASES, mount
from ...tddata.boards import ROUTING, OWNERSHIP, SPECIAL
from ...tdpins.compare import run
from ..divider.__main__ import mounts

HERE = Path(__file__).resolve().parent
DIVIDER = HERE.parents[1]/"tdcarry/divider.xum"


def reader(args):
    args.passes = True
    args.extended = args.archive/"tdcarry/routing-verify-1"
    cmd = mounts(args)
    for filename in ("ties", "review"):
        mount(cmd, HERE/(filename+".py"), filename+".py")
    mount(cmd, HERE.parents[1]/"tdcarry/edit.py", "edit.py")
    mount(cmd, args.archive/"tdcarry/join-1/model/expanded/device.toml", "expanded.toml")
    if args.e7:
        mount(cmd, args.e7/"data/inferred.json", "e7.json")
    save_report(args.out/"cases.json", json.dumps(CASES)+"\n")
    mount(cmd, args.out/"cases.json", "cases.json")
    if args.action == "prepare":
        folder = args.out/"data"
        folder.mkdir()
        cmd.extend(["--bind", folder, "/out"])
    elif args.action == "cross":
        groups = [("routing-c12d9068", ROUTING), ("ownership-99b982b4", OWNERSHIP),
                  ("special-28e455b1", SPECIAL)]
        names = []
        for directory, items in groups:
            for key in items:
                path = args.archive/"tddata"/directory/key/"td"
                mount(cmd, path/"design.pnl", "plans/"+key)
                mount(cmd, path/"design.bit", "images/"+key)
                names.append(key)
        save_report(args.out/"history.json", json.dumps(names)+"\n")
        mount(cmd, args.out/"history.json", "history.json")
    else:
        prior = args.archive/"tdcarry/join-prod-1"
        for root in (prior, args.production):
            require((root/"revision.txt").read_text().strip() == REVISION, "program mismatch")
        for case in CASES:
            sample = args.archive/"tdcarry/join-td-1"/case/"td"
            for name in ("design.bit", "check.pnl"):
                mount(cmd, sample/name, f"vendor/{case}/{name}")
            mount(cmd, prior/"expanded"/case/"delivery", "prior/"+case)
        mount(cmd, args.production, "actual")
    # CPU 3 also hosts other offline comparisons. Keep the compute cap,
    # but do not count time waiting for that CPU as verification work.
    proc = subprocess.run(["prlimit", "--cpu=180", "--", *BOX, *cmd,
                           "/usr/bin/python3", "-SB", "/review.py", args.action],
                          stdin=subprocess.DEVNULL, env={"PATH":"/usr/bin:/bin"},
                          capture_output=True, text=True, timeout=900)
    save_report(args.out/"audit.log", proc.stderr)
    save_report(args.out/"report.json", proc.stdout)
    require(proc.returncode == 0, args.action)


def produce(args):
    kit = args.archive/"eg4-53278589939"
    require((kit/"revision.txt").read_text().strip() == REVISION, "wrong Actions binary")
    save_report(args.out/"revision.txt", REVISION+"\n")
    model = (args.prepared/"data").resolve(strict=True)
    pins = args.archive/"tdcarry/join-1/model/expanded"
    exe = kit/"xumi"
    common = ["--ro-bind", exe, "/xumi", *libs([exe]), "--chdir", "/work"]
    built = run(["--bind", args.out, "/work", *common,
                 "--ro-bind", model/"device.toml", "/model/device.toml",
                 "/xumi", "device", "compile", "/model", "--out", "compiled"], args.out/"compile.log")
    require(built.returncode == 0, "device compilation")
    results = {}
    tests = {"open":None, "conflict":None, "omission":None}
    for name in ("base", *tests, *(key for key in CASES if key != "base")):
        key, init, clock, _ = CASES.get(name, CASES["base"])
        part = ((model/(name+".toml"), "/model/device.toml") if name in tests
                else (args.out/"compiled", "/model"))
        root = args.out/name
        root.mkdir()
        trial = run(["--bind", root, "/work", *common, "--ro-bind", *part,
                     "--ro-bind", DIVIDER, "/divider.xum", "--ro-bind", pins/(clock+".json"), "/pins.json",
                     "/xumi", "implement", "/divider.xum", "-P", f"KEY={key}", "-P", f"INIT={init}",
                     "--device-data", "/model", "--pins", "/pins.json", "--seed", "1", "--out", "delivery"],
                    root/"implement.log")
        if name in ("open", "conflict"):
            require(trial.returncode == 1 and "E_IMPLEMENT" in trial.stderr and
                    not (root/"delivery").exists(), "unexpected "+name)
            results[name] = "E_IMPLEMENT"
        else:
            require(trial.returncode == 0 and json.loads(trial.stdout)["implementation"] == "native", name)
            results[name] = "delivered"
    save_report(args.out/"status.json", json.dumps(dict(revision=REVISION, cases=results), indent=2)+"\n")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    actions = parser.add_subparsers(dest="action", required=True)
    for action in ("prepare", "cross", "audit"):
        sub = actions.add_parser(action)
        sub.add_argument("--e7", type=Path)
        if action == "audit":
            sub.add_argument("--production", type=Path, required=True)
    actions.add_parser("produce").add_argument("--prepared", type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    args.archive = args.archive.resolve(strict=True)
    args.out = args.out.resolve()
    args.out.mkdir()
    if args.action == "produce":
        produce(args)
    else:
        reader(args)


if __name__ == "__main__":
    main()
