"""Offline study of EG4 slice modes using only normal TD exports and a pinned Actions binary."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ....evidence_output import save_report
from ....stage133bind.sandbox import libs
from ...td.reports import require
from ...tdclock.mesh import inspector
from ...tdpins.compare import run
from ..change import REVISION
from ..joint import CASES, mount
from ..replay import calibration

HERE = Path(__file__).resolve().parent
CARRY = HERE.parent


def prepare(args):
    command = inspector()
    if args.action == "taps":
        root = args.archive/"tdcarry"
        for name, origin in (("hand", root/"modes-plans-1/data/chain/base/base"),
                             ("other", root/"join-plans-2/inputs/base")):
            for ext in (".pnl", ".adc"):
                mount(command, origin.with_suffix(ext), name+ext)
        return command
    for label, slug in (("train", "training"), ("remote", "test")):
        for z in (2, 3):
            origin = args.archive/f"tdcarry/select-{slug}-2/z{z}-0/td"
            mount(command, origin/"check.pnl", f"{label}/{z}.pnl")
            mount(command, args.archive/f"tdcarry/select-inputs-2/{slug}/z{z}-0.adc", f"{label}/{z}.adc")
    mount(command, args.archive/"tdroutes/clk-full-id-2/hand_blink/td/check.pnl", "pinned.pnl")
    mount(command, args.archive/"td/20270101-066b90fb/hand_blink/default-1/inputs/top.adc", "pinned.adc")
    return command


def reader(args):
    archive = args.archive
    args.original = archive/"tddata"
    args.fields = archive/"tdhalves/d057b06b/fields.json"
    args.hand = args.original/"others-eede0e55/hand_blink/default-1/td"
    command = calibration(args)
    mount(command, CARRY/"model.py", "model.py")
    mount(command, CARRY/"audit.py", "circuit.py")
    mount(command, CARRY/"edit.py", "edit.py")
    mount(command, CARRY.parent/"tdclock/fanout_check.py", "fanout.py")
    save_report(args.out/"cases.json", json.dumps(CASES)+"\n")
    mount(command, args.out/"cases.json", "cases.json")
    if args.action in ("train", "verify"):
        labels = ["train"] if args.action == "train" else ["remote", "chain", "breaks"]
        for label in labels:
            mount(command, args.captured/label, "td/"+label)
            mount(command, args.inputs/"data"/label, "plan/"+label)
        if args.action == "train":
            for z in (2, 3):
                mount(command, archive/f"tdcarry/select-training-2/z{z}-0/td/design.bit", f"old/{z}.bit")
        else:
            for z in (2, 3):
                mount(command, archive/f"tdcarry/select-test-2/z{z}-0/td/design.bit", f"old/{z}.bit")
            mount(command, archive/"tdroutes/clk-full-id-2/hand_blink/td/design.bit", "old/chain.bit")
    if args.action != "train":
        mount(command, args.calibrated/"data/controls.json", "controls.json")
    if args.action == "residual":
        mount(command, args.captured/"taps", "td/taps")
        mount(command, args.inputs/"data/taps", "plan/taps")
        mount(command, args.confirmed/"data/inferred.json", "observed.json")
    if args.action in ("e7", "residual"):
        from .history.__main__ import entries
        groups = entries()
        for group in (("early", "middle", "late") if args.action == "residual" else ("middle", "late")):
            save_report(args.out/(group+".json"), json.dumps(list(groups[group]))+"\n")
            mount(command, args.out/(group+".json"), group+".json")
            for case, folder in groups[group].items():
                for ext in ("pnl", "bit"):
                    source = args.original/folder/case/"td"/("design."+ext)
                    mount(command, source, "samples/"+case+"."+ext)
        if args.action == "residual":
            return command
        for tag in ("base", "MODE_RIPPLE", "DEMUX0_E", "DEMUX1_E", "LSFXMUX0_SUM", "LSFXMUX1_SUM"):
            name = "z3_"+tag
            mount(command, args.captured/"train"/name/name/"td", "singles/"+tag)
        for source, dest in ((args.training/"data/candidate.json", "candidate.json"),
                             (args.confirmed/"data/inferred.json", "observed.json"),
                             (args.ties/"data/device.toml", "ties.toml"),
                             (args.model/"data/extra.json", "extra.json")):
            mount(command, source, dest)
    if args.action == "model":
        mount(command, args.verified/"report.json", "verified.json")
        mount(command, args.part, "part")
    if args.action == "audit":
        for source in (args.previous, args.production):
            require((source/"revision.txt").read_text().strip() == REVISION, "production revision")
        mount(command, args.production, "production")
        mount(command, args.previous/"expanded", "previous")
        mount(command, args.vendor, "vendor")
        mount(command, args.requests, "requests")
    return command


def produce(args):
    kit = args.archive/"eg4-53278589939"
    require((kit/"revision.txt").read_text().strip() == REVISION, "Actions revision")
    exe = (kit/"xumi").resolve(strict=True)
    save_report(args.out/"revision.txt", REVISION+"\n")
    flags = ["--ro-bind", exe, "/xumi", *libs([exe]), "--chdir", "/work"]
    part = (args.model/"data").resolve(strict=True)
    pack = args.out/"build"
    pack.mkdir()
    result = run(["--bind", pack, "/work", *flags, "--ro-bind", part/"device.toml", "/part/device.toml",
                  "/xumi", "device", "compile", "/part", "--out", "compiled"], pack/"compile.log")
    require(result.returncode == 0, "compilation")
    report = {}
    for name, (key, init, clock, _) in (CASES | {"conflict":[3,0,"base",0]}).items():
        folder = args.out/name
        folder.mkdir()
        model = (part/"conflict.toml", "/data/device.toml") if name == "conflict" else (pack/"compiled", "/data")
        task = run(["--bind", folder, "/work", *flags, "--ro-bind", *model,
                    "--ro-bind", CARRY/"divider.xum", "/divider.xum",
                    "--ro-bind", part/(clock+".json"), "/pins.json",
                    "/xumi", "implement", "/divider.xum", "-P", f"KEY={key}", "-P", f"INIT={init}",
                    "--device-data", "/data", "--pins", "/pins.json", "--seed", "1",
                    "--out", "delivery"], folder/"implement.log")
        if name == "conflict":
            require(task.returncode == 1 and "E_IMPLEMENT" in task.stderr and
                    not (folder/"delivery").exists(), "mode conflict")
            report[name] = "E_IMPLEMENT"
        else:
            require(task.returncode == 0 and json.loads(task.stdout)["implementation"] == "native", name)
            report[name] = "native"
    save_report(args.out/"status.json", json.dumps(report, indent=2)+"\n")


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("archive", "out"):
        parser.add_argument("--"+name, type=Path, required=True)
    actions = parser.add_subparsers(required=True, dest="action")
    for name, fields in dict(prepare=(), taps=(), train=("inputs", "captured"), verify=("inputs", "captured", "calibrated"),
                             residual=("calibrated", "captured", "inputs", "confirmed"),
                             e7=("calibrated", "captured", "training", "confirmed", "ties", "model"),
                             model=("calibrated", "verified", "part"), produce=("model",),
                             audit=("calibrated", "previous", "vendor", "production", "requests")).items():
        step = actions.add_parser(name)
        for field in fields:
            step.add_argument("--"+field, type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    args.out = args.out.resolve()
    args.archive = args.archive.resolve(strict=True)
    args.out.mkdir()
    if args.action == "produce":
        return produce(args)
    command = prepare(args) if args.action in ("prepare", "taps") else reader(args)
    modules = ["variants", "main"]
    if args.action in ("train", "verify", "residual"):
        modules.append("controls_check")
    if args.action == "residual":
        mount(command, args.captured/"taps", "td/taps")
        mount(command, args.inputs/"data/taps", "plan/taps")
        mount(command, args.confirmed/"data/inferred.json", "observed.json")
    if args.action in ("e7", "residual"):
        modules.append("e7_check")
    if args.action in ("model", "audit"):
        modules.append("projection_check")
    for name in modules:
        mount(command, HERE/(name+".py"), name+".py")
    data = args.out/"data"
    data.mkdir()
    proc = run([*command, "--bind", data, "/out", "/usr/bin/python3", "-SB", "/main.py", args.action],
               args.out/"diagnostics.log")
    if proc.stdout:
        save_report(args.out/"report.json", proc.stdout)
    require(proc.returncode == 0, args.action)


if __name__ == "__main__":
    main()
