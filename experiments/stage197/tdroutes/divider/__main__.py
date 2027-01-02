"""Offline only: extend the matched divider; keep targets out of native generation."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ....evidence_output import save_report
from ....stage133bind.sandbox import libs
from ...td.reports import require
from ...tddata.boards import PILOT, OTHERS, RESERVE, FRESH
from ...tddata.boards import SERIAL, SWITCHES, SELECTORS, BOUNDARY, ROUTING, OWNERSHIP, SPECIAL
from ...tdcarry.native import REVISION
from ...tdcarry.replay import calibration
from ...tdpins.compare import run


HERE = Path(__file__).resolve().parent
SRC = HERE.parents[1]


def mounts(args):
    args.original = args.archive/"tddata"
    args.fields = args.archive/"tdhalves/d057b06b/fields.json"
    args.hand = args.original/"others-eede0e55/hand_blink/default-1/td"
    route = args.archive/"tdroutes"
    reader = calibration(args)

    def mount(path, dest):
        reader.extend(["--ro-bind", path.resolve(strict=True), "/"+dest])

    for name in ("audit", "native", "branches", "transfer", "same", "turn", "selection",
                 "tiles", "coverage", "sources", "separate", "gaps", "conductors"):
        mount(HERE.parent/(name+".py"), name+".py")
    mount(SRC/"tdclock/fanout_check.py", "fanout.py")
    mount(SRC/"tdcarry/model.py", "model.py")
    mount(SRC/"tdcarry/audit.py", "logic.py")
    mount(HERE/"paths.py", "paths.py")
    for name, path in dict(
        inputs="isolated-inputs/inputs", calibration="isolated-cal", train="train-0898fceb",
        turn="turn-49adfec7", outputs="outputs-eabf0cb6", neighbor="neighbor-9c93d956",
        distant="distant-c448aa10", turns="turns-final", moves="moves-0cfd315d",
        learned="learn-separated-7aa78a44/fields", profiles="grid-own-99b982b4/model",
    ).items():
        mount(route/path, name)
    mount(args.archive/"tdgraph/b919edc3/td/x0y0_x40y71_dr_object.dmp", "full.dmp")
    for label in ("first", "ab", "cd", "both"):
        group = "verify-163c60f9" if label == "both" else "single-163c60f9"
        mount(args.archive/"tdpins"/group/label, "controls/"+label)
    for name, path in dict(adjacent="train-7e3453f5", far="test-0809fffb",
                           boundary="boundaries-284f3d3e").items():
        mount(args.original/path, name)
    mount(HERE/"learn.py", "learn.py")
    if args.action is learn:
        return reader
    if getattr(args, "extended", None):
        require(args.passes, "additional sources require --passes")
        mount(args.extended/"data/extended.json", "extended.json")
    if getattr(args, "targeted", None):
        require(args.extended, "targeted data also require the first cross-check")
        mount(args.targeted/"data/targeted.json", "targeted.json")
        mount(HERE/"targeted.py", "targeted.py")
    for folder, cases in [("pilot-eede0e55", PILOT), ("others-eede0e55", OTHERS),
                          ("reserve-7c96323e", RESERVE), ("fresh-8c07a164", FRESH)]:
        for case in cases:
            mount(args.original/folder/case/"td/design.pnl", "plans/"+case)
    mount(route/"clk-full-id-2/yadan_blink/td/check.pnl", "divider.pnl")
    mount(args.archive/"tdcarry/model-1/model/divider", "before")
    return reader


def learn(args):
    cmd = mounts(args)
    if args.candidate:
        cmd.extend(["--ro-bind", (args.candidate/"data/candidate.json").resolve(strict=True), "/candidate.json"])
        groups = [("routing-c12d9068", ROUTING), ("ownership-99b982b4", OWNERSHIP), ("special-28e455b1", SPECIAL)]
    else:
        groups = [("serial-78ce7a43", SERIAL), ("switches-b1f8e2f2", SWITCHES),
                  ("selectors-7aa78a44", SELECTORS), ("boundary-730dd1cb", BOUNDARY)]
    names = []
    for folder, cases in groups:
        for case in cases:
            sample = args.original/folder/case/"td"
            cmd.extend(["--ro-bind", sample/"design.pnl", "/plans/"+case,
                        "--ro-bind", sample/"design.bit", "/images/"+case])
            names.append(case)
    save_report(args.out/"files.json", json.dumps(names)+"\n")
    (args.out/"data").mkdir()
    result = run([*cmd, "--bind", args.out/"data", "/out", "--ro-bind", args.out/"files.json", "/files.json",
                  "/usr/bin/python3", "-SB", "/learn.py"], args.out/"learn.log")
    save_report(args.out/"learn.json", result.stdout)
    require(result.returncode == 0, "source calibration")


def prepare(args):
    work = args.out/"data"
    work.mkdir()
    result = run([*mounts(args), "--bind", work, "/out", "/usr/bin/python3", "-SB", "/paths.py",
                  *(["--passes"] if args.passes else [])],
                 args.out/"prepare.log")
    save_report(args.out/"inventory.json", result.stdout)
    require(result.returncode == 0, "route analysis")


def produce(args):
    kit = (args.archive/"eg4-53271304150").resolve(strict=True)
    require((kit/"revision.txt").read_text().strip() == REVISION, "Actions revision")
    exe = kit/"xumi"
    flags = ["--ro-bind", exe, "/xumi", *libs([exe]), "--chdir", "/work"]
    part = (args.prepared/"data").resolve(strict=True)
    pins = args.archive/"tdcarry/model-1/model/divider"
    save_report(args.out/"revision.txt", REVISION+"\n")
    built = run(["--bind", args.out, "/work", *flags, "--ro-bind", part/"device.toml", "/data/device.toml",
                 "/xumi", "device", "compile", "/data", "--out", "compiled"], args.out/"compile.log")
    require(built.returncode == 0, "compiled graph")
    cases = {"base":"base", "all":"all", "open":"open", "conflict":"base"}
    if (part/"busy.toml").exists():
        cases["busy"] = "base"
    cases["restore"] = "restore"
    results = {}
    for name, key in cases.items():
        package = (args.out/"compiled", "/device") if name not in ("conflict","busy") else (
            part/(name+".toml"), "/device/device.toml")
        work = args.out/name
        work.mkdir()
        attempt = run(["--bind", work, "/work", *flags, "--ro-bind", *package,
                       "--ro-bind", SRC/"tdcarry/divider.xum", "/divider.xum",
                       "--ro-bind", (part if key == "open" else pins)/(key+".json"), "/pins.json",
                       "/xumi", "implement", "/divider.xum", "--device-data", "/device",
                       "--pins", "/pins.json", "--seed", "1", "--out", "delivery"], work/"implement.log")
        if attempt.returncode:
            require(attempt.returncode == 1 and "E_IMPLEMENT:" in attempt.stderr
                    and not (work/"delivery").exists(), "unexpected error "+name)
            results[name] = "rejected"
        else:
            require(json.loads(attempt.stdout)["implementation"] == "native", "native result")
            results[name] = "delivered"
    save_report(args.out/"status.json", json.dumps(dict(revision=REVISION, cases=results), indent=2)+"\n")
    require(all(status == ("rejected" if case in ("conflict", "open", "busy") else "delivered")
                for case, status in results.items()), "check route outcomes")


def compare(args):
    require((args.production/"revision.txt").read_text().strip() == REVISION, "native revision")
    archive = args.archive
    cmd = mounts(args)
    for path, target in [(HERE/"read.py", "read.py"),
                         (archive/"tdcarry/produce-1/divider", "before-runs"),
                         (archive/"tdroutes/clk-full-id-2/yadan_blink/td/design.bit", "reference.bit"),
                         (args.production, "runs")]:
        cmd.extend(["--ro-bind", path.resolve(strict=True), "/"+target])
    for name in ("base", "all", "restore"):
        root = archive/"tdroutes/divider-td-1"/name/"td"
        for file in ("design.bit", "check.pnl"):
            cmd.extend(["--ro-bind", root/file, f"/vendor/{name}/{file}"])
    result = run([*cmd, "/usr/bin/python3", "-SB", "/read.py", *(["--passes"] if args.passes else [])],
                 args.out/"compare.log")
    save_report(args.out/"report.json", result.stdout)
    require(result.returncode == 0, "independent comparison")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    steps = parser.add_subparsers(required=True)
    calibration_step = steps.add_parser("learn")
    calibration_step.set_defaults(action=learn)
    calibration_step.add_argument("--candidate", type=Path)
    model = steps.add_parser("prepare")
    model.add_argument("--passes", action="store_true")
    model.add_argument("--extended", type=Path)
    model.add_argument("--targeted", type=Path)
    model.set_defaults(action=prepare)
    p = steps.add_parser("produce")
    p.set_defaults(action=produce)
    p.add_argument("--prepared", required=True, type=Path)
    c = steps.add_parser("compare")
    c.set_defaults(action=compare)
    c.add_argument("--production", required=True, type=Path)
    c.add_argument("--passes", action="store_true")
    c.add_argument("--extended", type=Path)
    c.add_argument("--targeted", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    args.archive = args.archive.resolve(strict=True)
    args.out = args.out.resolve()
    args.out.mkdir()
    args.action(args)


if __name__ == "__main__":
    main()
