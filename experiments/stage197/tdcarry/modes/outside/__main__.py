"""Study differences with the ninth merged package, without producing configuration."""
from argparse import ArgumentParser
import os
import json
from pathlib import Path

from .....evidence_output import save_report
from ....td.reports import require
from ....tdclock.mesh import inspector
from ...replay import calibration
from ....tdpins.compare import run
from ....tdroutes.divider.__main__ import mounts
from ...joint import mount, CASES
from ..history.__main__ import entries

HERE = Path(__file__).resolve().parent
SRC = HERE.parents[2]


def census(args):
    carry = args.archive/"tdcarry"
    args.action = main
    args.passes = True
    args.extended = carry/"routing-verify-1"
    cmd = mounts(args)
    whole = SRC/"tdcarry/whole"
    for name in ("scope", "classify"):
        mount(cmd, whole/(name+".py"), name+".py")
    mount(cmd, whole/"check.py", "prior.py")
    mount(cmd, SRC/"tdroutes/divider/read.py", "routes.py")
    mount(cmd, args.archive/"tdclock/5db6a3ee/training.json", "controls.json")
    mount(cmd, args.archive/"tdclock/217761e7/constants.json", "constants.json")
    mount(cmd, carry/"modes-cal-2/data/controls.json", "selectors.json")
    merged = carry/"connected-9"
    mount(cmd, merged/"data/device.toml", "combined.toml")
    mount(cmd, merged/"revision.txt", "revision.txt")
    for case in CASES:
        for file in ("check.pnl", "design.bit"):
            mount(cmd, carry/"join-td-1"/case/"td"/file, case+"/"+file)
        for file in ("report.json", "layout.json", "image.bit", "circuit.json"):
            mount(cmd, merged/case/"delivery"/file, case+"/"+file)
    history = {}
    for group in entries().values():
        history.update(group)
    save_report(args.out/"history.json", json.dumps(list(history))+"\n")
    mount(cmd, args.out/"history.json", "history.json")
    for case, folder in history.items():
        for ext in ("pnl", "bit"):
            mount(cmd, args.archive/"tddata"/folder/case/"td"/("design."+ext), "history/"+case+"."+ext)
    return cmd


def probes(args):
    cmd = inspector()
    for stem in ("x19y30-12", "x3y2-03"):
        for mask in (0,3):
            key = stem+"-"+str(mask)
            mount(cmd, args.archive/"tdroutes/clk-mux-td-2"/key/"td/check.pnl", "original/"+key+".pnl")
            mount(cmd, args.archive/"tdroutes/clk-more-inputs"/(key+".adc"), "original/"+key+".adc")
    return cmd


def reader(args):
    args.original = args.archive/"tddata"
    args.fields = args.archive/"tdhalves/d057b06b/fields.json"
    args.hand = args.original/"others-eede0e55/hand_blink/default-1/td"
    cmd = calibration(args)
    for name in ("controls_check", "variants"):
        mount(cmd, HERE.parent/(name+".py"), name+".py")
    mount(cmd, HERE/"probes.py", "probes.py")
    mount(cmd, args.archive/"tdcarry/connected-9/data/device.toml", "combined.toml")
    mount(cmd, args.archive/"tdcarry/whole-switches-1/extra.json", "switches.json")
    return cmd


def ingress(args):
    cmd = reader(args)
    for stem in ("x19y30-12", "x3y2-03"):
        for mask in (0,3):
            key = stem+"-"+str(mask)
            for src in ("design.bit", "check.pnl"):
                mount(cmd, args.archive/"tdroutes/clk-mux-td-2"/key/"td"/src, "original/"+key+"/"+src)
    mount(cmd, args.archive/"tdcarry/modes-ingress-runs-1/ingress", "td/ingress")
    mount(cmd, args.archive/"tdcarry/modes-ingress-plan-1/data/ingress", "plan/ingress")
    return cmd


def arcs(args):
    from .terminals import SOURCES
    cmd = inspector()
    table = {}
    for batch in entries().values():
        table.update(batch)
    for label, case in SOURCES.items():
        mount(cmd, args.archive/"tddata"/table[case]/case/"td/design.pnl", "original/"+label+".pnl")
        signal = case.partition("/")[0]
        mount(cmd, args.archive/"tdroutes/clk-full-again-1/second"/(signal+".adc"), "original/"+label+".adc")
    mount(cmd, HERE/"probes.py", "probes.py")
    return cmd


def arc_fields(args):
    from .terminals import SOURCES
    cmd = reader(args)
    table = {}
    for batch in entries().values():
        table.update(batch)
    for label, case in SOURCES.items():
        for ext in ("pnl","bit"):
            mount(cmd, args.archive/"tddata"/table[case]/case/"td"/("design."+ext), "original/"+label+"."+ext)
    mount(cmd, HERE/"terminals.py", "terminals.py")
    root = args.archive/"tdcarry"
    mount(cmd, root/"modes-arcs-plan-1/data/arcs", "plans")
    mount(cmd, root/"modes-arcs-runs-1/arcs", "observed")
    mount(cmd, root/"modes-ingress-analysis-2/data/extra.json", "ingress.json")
    mount(cmd, root/"join-plans-2/inputs/base.pnl", "target.pnl")
    return cmd


def storage(args, cmd=None):
    if cmd is None:
        cmd = inspector()
    table = {}
    for batch in entries().values():
        table.update(batch)
    for n, code in (("early","timing-41"), ("late","default-18"), ("local","timing-2")):
        key = "hand_blink/"+code
        base = args.archive/"tddata"/table[key]/key/"td"
        mount(cmd, base/"design.pnl", n+".pnl")
        mount(cmd, args.archive/"tdroutes/clk-full-again-1/second/hand_blink.adc", n+".adc")
    for z in ("2","3"):
        tag = "z"+z
        mount(cmd, args.archive/"tdcarry/select-training-2"/(tag+"-0")/"td/check.pnl", tag+".pnl")
        mount(cmd, args.archive/"tdcarry/select-inputs-2/training"/(tag+"-0.adc"), tag+".adc")
    if args.action == "storage":
        mount(cmd, HERE/"probes.py", "probes.py")
    return cmd


def omissions(args):
    cmd = inspector()
    for label in ("training", "test"):
        for z in ("2", "3"):
            name = "z"+z+"-0"
            base = label+"-"+z
            mount(cmd, args.archive/("tdcarry/select-"+label+"-2")/name/"td/check.pnl", base+".pnl")
            mount(cmd, args.archive/"tdcarry/select-inputs-2"/label/(name+".adc"), base+".adc")
    return cmd


def reset(args):
    cmd = reader(args)
    storage(args,cmd)
    table = {}
    for batch in entries().values():
        table.update(batch)
    for n, key in (("early","timing-41"), ("late","default-18"), ("local","timing-2")):
        case = "hand_blink/"+key
        mount(cmd, args.archive/"tddata"/table[case]/case/"td/design.bit", n+".bit")
    for n in ("z2","z3"):
        mount(cmd, args.archive/"tdcarry/select-training-2"/(n+"-0")/"td/design.bit", n+".bit")
    mount(cmd, HERE/"storage.py", "storage.py")
    mount(cmd, HERE/"arc_fields.py", "arc_fields.py")
    mount(cmd, HERE/"terminals.py", "terminals.py")
    root = args.archive/"tdcarry"
    mount(cmd, root/"modes-storage-runs-1/storage", "observed")
    mount(cmd, root/"modes-storage-plan-1/data/storage", "plans")
    mount(cmd, root/"modes-arc-fields-1/data/switches.json", "additional.json")
    mount(cmd, root/"modes-ingress-analysis-2/data/extra.json", "ingress.json")
    return cmd


def enable(args):
    cmd = inspector()
    for key in ("first", "middle"):
        name = key+"_base"
        base = args.archive/"tdcarry/modes-arcs-runs-1/arcs"/name/name/"td"
        mount(cmd, base/"check.pnl", key+".pnl")
        mount(cmd, args.archive/"tdroutes/clk-full-again-1/second/hand_blink.adc", key+".adc")
    return cmd


def enable_fields(args):
    cmd = reader(args)
    for module in ("enable", "storage", "reset", "arc_fields", "terminals"):
        mount(cmd, HERE/(module+".py"),module+".py")
    root = args.archive/"tdcarry"
    for key in ("first","middle"):
        name = key+"_base"
        for src, ext in (("check.pnl",".pnl"), ("design.bit",".bit")):
            mount(cmd, root/"modes-arcs-runs-1/arcs"/name/name/"td"/src, key+ext)
    mount(cmd, root/"modes-enable-runs-1/enable", "observed")
    mount(cmd, root/"modes-enable-plan-1/data/enable", "plans")
    mount(cmd, root/"whole-fields-1/extra.json", "previous.json")
    for key, path in (("ingress","modes-ingress-analysis-2/data/extra.json"),
                      ("selection","modes-arc-fields-1/data/switches.json"),
                      ("pad","modes-reset-2/data/switches.json")):
        mount(cmd, root/path, key+".json")
    return cmd


def review(args):
    cmd = reader(args)
    root = args.archive/"tdcarry"
    for tag, name in (("ingress","modes-ingress-analysis-2/data/codes.json"),
                      ("clock","modes-ingress-analysis-2/data/extra.json"),
                      ("measure","modes-arc-fields-1/data/measurements.json"),
                      ("active","modes-arc-fields-1/data/switches.json"),
                      ("reset","modes-reset-2/data/switches.json"),
                      ("words","modes-enable-fields-2/data/words.json"),
                      ("sites","modes-enable-fields-2/data/sites.json"),
                      ("outside","modes-outside-1/data/cross.json")):
        mount(cmd, root/name,tag+".json")
    for module in ("arc_fields","terminals"):
        mount(cmd, HERE/(module+".py"),module+".py")
    for group, cases in entries().items():
        save_report(args.out/(group+".json"), json.dumps(list(cases))+"\n")
        mount(cmd, args.out/(group+".json"), group+".json")
        for case, folder in cases.items():
            for ext in ("pnl","bit"):
                mount(cmd,args.original/folder/case/"td"/("design."+ext),"history/"+case+"."+ext)
    return cmd


def near_misses(args):
    cmd = omissions(args)
    root = args.archive/"tdcarry"
    for key in ("omissions","pin_controls"):
        mount(cmd,HERE/(key+".py"),key+".py")
    for step, name in (("omit","omissions"),("pin","pins")):
        mount(cmd,root/("modes-"+step+"-plan-1/data")/name,"plans/"+name)
        mount(cmd,root/("modes-"+step+"-runs-1")/name,"observed/"+name)
    for key in ("training","test"):
        for z in ("2","3"):
            mount(cmd,root/("select-"+key+"-2")/("z"+z+"-0")/"td/design.bit",key+"-"+z+".bit")
    return cmd


def main():
    cli = ArgumentParser(description=__doc__)
    for key in ("archive", "out"):
        cli.add_argument("--"+key, type=Path, required=True)
    actions = dict(probes=probes, census=census, ingress=ingress, arcs=arcs, arc_fields=arc_fields,
                   storage=storage, omissions=omissions, reset=reset, pins=omissions, enable=enable, enable_fields=enable_fields,
                   review=review, near_misses=near_misses)
    cli.add_argument("action", choices=actions)
    args = cli.parse_args()
    args.archive = args.archive.resolve(strict=True)
    args.out = args.out.resolve()
    require(args.out.parent == args.archive/"tdcarry" and args.out.name.startswith("modes-"), "private output")
    require(os.sched_getaffinity(0) == {3}, "taskset -c 3")
    os.umask(0o077)
    args.out.mkdir()
    module = args.action
    command = actions[module](args)
    mount(command, HERE/({"arcs":"terminals", "pins":"pin_controls"}.get(module,module)+".py"), "main.py")
    data = args.out/"data"
    data.mkdir()
    worker = run([*command, "--bind", data, "/out", "/usr/bin/python3", "-SB", "/main.py"],
                 args.out/"diagnostics.log")
    if worker.stdout:
        save_report(args.out/"report.json", worker.stdout)
    require(worker.returncode == 0, module)


if __name__ == "__main__":
    main()
