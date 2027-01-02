"""Work only with the approved offline archive. Run TD separately after native delivery."""
import argparse
import json
import os
from pathlib import Path

from ....evidence_output import save_report
from ....stage133bind.sandbox import libs
from ...td.reports import require
from ...tdclock.mesh import inspector
from ...tddata.__main__ import LABELS
from ...tdpins.compare import run
from ..connected.__main__ import REVISION
from ..joint import mount
from ..replay import calibration

BUILDS = {
    "53313691404": REVISION,
    "53318443495": "e4243a6cad047836db5e8bb35f995a6b83ad393e6b5faebdf34be29eecceeac3",
    "53319933140": "64575bfa923686d36ff9208bf513f73a3c89a1a4a75d59d095be433636910896",
}

HERE = Path(__file__).resolve().parent
CASES = dict(base=(3, 0, "base", 0), near=(2, 5998973, "all", 63),
             inverse=(2, 2389634, "base", 11), restore=(3, 0, "restore", 0))


def produce(kit, frozen, out, cases):
    exe = kit/"xumi"
    tools = ["--ro-bind", exe, "/xumi", *libs([exe]), "--chdir", "/work"]

    for name, (key, init, clock, _) in cases.items():
        dest = out/name
        dest.mkdir()
        result = run(["--bind", dest, "/work", *tools, "--ro-bind", frozen/"pack", "/part",
                      "--ro-bind", HERE.parent/"pins_only/divider.xum", "/divider.xum",
                      "--ro-bind", frozen/"data"/(clock+".json"), "/pins.json",
                      "/xumi", "implement", "/divider.xum", "--pins", "/pins.json",
                      "--device-data", "/part", "-P", f"KEY={key}", "-P", f"INIT={init}",
                      "--seed", "1", "--out", "delivery"], dest/"implement.log")
        if (name == "inverse" or name.startswith("probe")) and result.returncode == 1:
            require(result.stderr.startswith("E_IMPLEMENT") and "joint search budget exhausted" in result.stderr
                    and not (dest/"delivery").exists(), "unexpected inverse failure")
            continue
        require(result.returncode == 0 and json.loads(result.stdout)["implementation"] == "native", name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("produce", "audit", "probe", "subsets"))
    parser.add_argument("--build", choices=BUILDS, default="53313691404")
    parser.add_argument("--graph", choices=("connected-14", "connected-16"), default="connected-14")
    parser.add_argument("--reference", type=Path, help="earlier produce and TD reload, for audit only")
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    archive = args.archive.resolve(strict=True)
    carry = archive/"tdcarry"
    frozen = carry/args.graph
    out = args.out.resolve()
    require(out.parent == carry and out.name.startswith("novel-"), "private output")
    require(os.sched_getaffinity(0) == {3}, "taskset -c 3")
    os.umask(0o077)
    kit = archive/("eg4-"+args.build)
    revision = BUILDS[args.build]
    require((kit/"revision.txt").read_text().strip() == revision, "Actions revision")
    if args.action != "audit":
        require(not args.reference, "reference during production")
        out.mkdir()
        save_report(out/"graph.txt", args.graph+"\n")
        save_report(out/"revision.txt", revision+"\n")
    if args.action in ("probe", "subsets"):
        # Preserve the original reduction order when changing the compiler.
        if args.action == "probe":
            values = [0, *[1 << i for i in range(23) if 2389634 >> i & 1],
                      292482, 30338, 13954, 22146, 26242, 29314, 28802, 29186, 29184]
        else:
            values = [v for v in range(29185) if v & 29184 == v]
        cases = {f"probe{v}": (2, v, "base", v.bit_count()+2) for v in values}
        produce(kit, frozen, out, cases)
        save_report(out/"cases.json", json.dumps(cases)+"\n")
        for name in cases:
            print(name, "delivered" if (out/name/"delivery").exists() else "E_IMPLEMENT")
        return
    if args.action == "produce":
        produce(kit, frozen, out, CASES)
        save_report(out/"cases.json", json.dumps(CASES)+"\n")
        cmd = inspector()
        save_report(out/"labels.json", json.dumps(LABELS)+"\n")
        mount(cmd, out/"labels.json", "tables.json")
        for name in ("predict", "sites", "workloads"):
            mount(cmd, HERE.parents[1]/"tddata"/(name+".py"), name+".py")
        mount(cmd, HERE.parent/"feedback.py", "feedback.py")
        mount(cmd, HERE.parent/"edit.py", "edit.py")
        mount(cmd, carry/"join-plans-2/inputs", "plans")
        (out/"inputs").mkdir()
        cmd.extend(["--bind", out/"inputs", "/inputs"])
    else:
        require((out/"graph.txt").read_text().strip() == args.graph and
                (out/"revision.txt").read_text().strip() == revision and
                (out/"cases.json").read_text() == json.dumps(CASES)+"\n", "frozen inputs")
        args.original = archive/"tddata"
        args.fields = archive/"tdhalves/d057b06b/fields.json"
        args.hand = args.original/"others-eede0e55/hand_blink/default-1/td"
        reference = args.reference.resolve(strict=True) if args.reference else out
        require(reference.parent == carry and reference.name.startswith("novel-"), "private reference")
        cmd = calibration(args)
        mount(cmd, reference/"loaded", "loaded")
        mount(cmd, reference/"inputs", "reference")
        mount(cmd, out, "out")
        mount(cmd, frozen/"data/device.toml", "device.toml")
        mount(cmd, HERE.parent/"whole/check.py", "whole.py")
        for name in ("base", "clock", "zero"):
            mount(cmd, frozen/name/"delivery/image.bit", name+".bit")
    mount(cmd, out/"cases.json", "cases.json")
    mount(cmd, HERE/"worker.py", "worker.py")
    proc = run([*cmd, "/usr/bin/python3", "-SB", "/worker.py", args.action, args.graph], out/(args.action+".log"))
    require(proc.returncode == 0, args.action)
    save_report(out/(args.action+".json"), proc.stdout)
    if args.action == "audit":
        require(json.loads(proc.stdout)["inverse"]["native"] == "delivered", "inverse not delivered")


if __name__ == "__main__":
    main()
