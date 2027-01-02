"""Hold the three output/input pads fixed while testing explicit unused-pin options."""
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
from ..joint import CASES, mount
from .options import GROUPS

REVISION = "b8f04b7f200c143107c438f57d84cf327f44d7a753a3f26c6f08b3200cfb8757"
HERE = Path(__file__).resolve().parent
EXTRA = ("none", "keeper", "pulldown")


def comparison(args, action, cases, names):
    archive = args.archive
    reader = inspector()
    for file in ("audit", "properties", "unused_check"):
        mount(reader, HERE/(file+".py"), file+".py")
    mount(reader, HERE.parents[1]/"tdpads/selection.py", "literal.py")
    mount(reader, args.out/"cases.json", "cases.json")
    mount(reader, archive/"tdcarry/transport-cmd-version-1/original/flow.tcl", "version/original/flow.tcl")
    for design, root in cases.items():
        original = archive/("tdcarry/join-td-1/base" if design == "yadan_blink"
                            else "tdroutes/clk-full-id-2/"+design)
        for file in ("check.pnl", "design.bit"):
            mount(reader, original/"td"/file, design+"/"+file)
        for name in names:
            for file in ("sample.json", "td.log", "flow.tcl", "td/check.pnl", "td/design.bit"):
                mount(reader, root/name/file, design+"/"+name+"/"+file)
    latest = archive/"tdcarry/connected-7"
    mount(reader, latest/"data/device.toml", "input.toml")
    if action == "train":
        reader.extend(["--bind", args.out/"data", "/data"])
    else:
        for variant in ("base", "pull_led"):
            mount(reader, archive/"tdpads/single"/variant/"td/design.bit", "pad/"+variant)
        for name in CASES:
            mount(reader, archive/"tdcarry/join-td-1"/name/"td/design.bit", "vendor/"+name)
            for i in (6, 7):
                mount(reader, archive/f"tdcarry/connected-{i}"/name/"delivery", f"{i}/"+name)
        for name in (*CASES, *EXTRA):
            mount(reader, args.out/name/"delivery", "runs/"+name)
        mount(reader, args.out/"fields.json", "fields.json")
    proc = run([*reader, "/usr/bin/python3", "-SB", "/unused_check.py", action], args.out/(action+".log"))
    save_report(args.out/(action+".json"), proc.stdout)
    require(proc.returncode == 0, action)


def produce(args):
    kit = args.archive/"eg4-53313691404"
    original = args.archive/"tdcarry/connected-7/data"
    exe = kit/"xumi"
    tools = ["--ro-bind", exe, "/xumi", *libs([exe]), "--chdir", "/work"]
    source = "experiments/stage197/tdcarry/pins_only/divider.xum"
    save_report(args.out/"divider.xum", read_bytes(REVISION, source).decode())
    for name in ("pullup", *EXTRA, "conflict"):
        dest = args.out/("pack-"+name)
        dest.mkdir()
        proc = run(["--bind", dest, "/work", *tools,
                    "--ro-bind", args.out/"data"/(name+".toml"), "/part/device.toml",
                    "/xumi", "device", "compile", "/part", "--out", "pack"], dest/"compile.log")
        if name == "conflict":
            require(proc.returncode == 1 and "conflicting writes" in proc.stderr
                    and not (dest/"pack").exists(), "explicit zero not enforced")
        else:
            require(proc.returncode == 0, name+" compilation")
    for name, (key, init, clock, _) in (CASES | dict.fromkeys(EXTRA, CASES["base"])).items():
        dest = args.out/name
        dest.mkdir()
        policy = name if name in EXTRA else "pullup"
        pack = args.out/("pack-"+policy)/"pack"
        proc = run(["--bind", dest, "/work", *tools, "--ro-bind", pack, "/part",
                    "--ro-bind", args.out/"divider.xum", "/divider.xum",
                    "--ro-bind", original/(clock+".json"), "/pins.json",
                    "/xumi", "implement", "/divider.xum", "-P", f"KEY={key}", "-P", f"INIT={init}",
                    "--pins", "/pins.json", "--device-data", "/part", "--seed", "1", "--out", "delivery"],
                   dest/"implement.log")
        require(proc.returncode == 0 and json.loads(proc.stdout)["implementation"] == "native", name)


def main():
    cli = ArgumentParser(description=__doc__)
    for key in ("archive", "hand", "serial", "divider", "out"):
        cli.add_argument("--"+key, type=Path, required=True)
    args = cli.parse_args()
    args.archive = args.archive.resolve(strict=True)
    args.out = args.out.resolve()
    require(args.out.parent == args.archive/"tdcarry" and args.out.name.startswith("transport-"), "private output")
    require(os.sched_getaffinity(0) == {3}, "pin to CPU 3")
    for path in ("tdcarry/connected-6", "tdcarry/connected-7", "eg4-53313691404"):
        require((args.archive/path/"revision.txt").read_text().strip() == REVISION, "revision "+path)
    os.umask(0o077)
    args.out.mkdir()
    (args.out/"data").mkdir()
    cases = dict(revision=REVISION, edits=CASES, settings=GROUPS["pads"])
    save_report(args.out/"cases.json", json.dumps(cases)+"\n")
    comparison(args, "train", dict(hand_blink=args.hand), ("pullup", "none", "keeper"))
    data = args.out/"data"
    save_report(args.out/"fields.json", (data/"fields.json").read_text())
    produce(args)
    comparison(args, "audit", dict(hand_blink=args.hand, yadan_monitor=args.serial, yadan_blink=args.divider),
               GROUPS["pads"])


if __name__ == "__main__":
    main()
