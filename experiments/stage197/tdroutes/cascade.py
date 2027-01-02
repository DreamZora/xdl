"""Physical two-table controls. Both native and vendor legs are offline."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

WINDOWS = {
    "local": ("x3y54", "x3y54", ("",)),
    "east": ("x3y54", "x4y54", ("e1beg2",)),
    "spine": ("x3y53", "x3y54", ("n1beg0", "n1beg2")),
    "column": ("x7y54", "x9y54", ("e2beg4",)),
    "west": ("x38y4", "x37y4", ("w1beg2",)),
}
EDITS = dict(base=(0x0962,0xA6C5), first=(0x0D62,0xA6C5), second=(0x0962,0x26C4), restore=(0x0962,0xA6C5))
PINS = dict(zip("abcdefgy", ("2","3","4","5","11","12","13","10"), strict=True))
REVISION = "cf3ac622f2bb5832714a2fb575dc99ac51b6c00dd098953391d9ef4ce8317d9f"


def physical(second, local):
    if local:
        return second
    return sum(((second >> ((i & 12) | (i & 1) << 1 | (i & 2) >> 1)) & 1) << i for i in range(16))


def verilog(local, first, second):
    from ..tdhalves.fixtures import design
    left = design(0, "F", 0, f"{first:04X}").split("    EG_PHY_MSLICE")[1].split("    assign")[0]
    right = design(1, "F", 0, f"{physical(second, local):04X}").split("    EG_PHY_MSLICE")[1].split("    assign")[0]
    for pin, src in zip("abcd", ("ehfg" if local else "hefg"), strict=True):
        right = right.replace(f"1'b0, {pin}}}", f"1'b0, {src}}}")
    return ("module truth_probe(input a,b,c,d,e,f,g,output y);\n"
            "    wire [1:0] result, upper;\n    wire h = result[0];\n"
            "    EG_PHY_MSLICE"+left.replace("element (","producer (")
            +"    EG_PHY_MSLICE"+right.replace("element (","consumer (").replace(".f(result)",".f(upper)")
            +"    assign y = upper[0];\nendmodule\n")


def collect(args):
    from ..tdhalves.__main__ import build
    pads = "".join(f"set_pin_assignment {{{pin}}} {{LOCATION=P{PINS[pin]}; IOSTANDARD=LVCMOS33;}}\n"
                   for pin in "efg")
    for name, (source, target, _) in WINDOWS.items():
        adc = (pads + "set_inst_assignment {producer} {location = "+source+"z0;}\n"
               + "set_inst_assignment {consumer} {location = "+target+"z1;}\n")
        for case, (first, second) in EDITS.items():
            if build(args, args.out/name/case, verilog(source == target, first, second), adc, False):
                return 1
    return 0


def prepare(args):
    from ...evidence_output import save_report
    from ..tdpins.compare import run
    from ..tddata.__main__ import LABELS
    from .compare import calibration

    src = Path(__file__).resolve().parent.parent
    reader = calibration(args, src)
    save_report(args.out/"tables.json", json.dumps(LABELS)+"\n")
    for name, origin in dict(sites="tddata/sites", predict="tddata/predict",
                             chain="tdroutes/cascade", audit_chain="tdroutes/cascade_check").items():
        reader.extend(["--ro-bind", src/(origin+".py"), "/"+name+".py"])
    reader.extend(["--ro-bind", args.out/"tables.json", "/tables.json",
                   "--ro-bind", args.training.resolve(), "/training",
                   "--ro-bind", args.owners.resolve()/"model/inferred.json", "/inferred.json",
                   "--ro-bind", src/"tddata/window.toml", "/window.toml"])
    model = args.out/"model"
    if args.step == "prepare":
        model.mkdir()
        reader.extend(["--bind", model, "/model"])
    elif args.step == "compare":
        reader.extend(["--ro-bind", args.native.resolve()/"runs", "/runs",
                       "--ro-bind", args.vendor.resolve(), "/vendor"])
        if args.reencoded:
            reader.extend(["--ro-bind", args.reencoded.resolve(), "/reencoded"])
        else:
            (args.out/"sources").mkdir()
            reader.extend(["--bind", args.out/"sources", "/export"])
    else:
        reader.extend(["--ro-bind", args.native.resolve()/"runs", "/runs"])
    result = run([*reader, "/usr/bin/python3", "-SB", "/audit_chain.py"], args.out/"check.log")
    if result.returncode:
        raise ValueError("see private cascade check.log")
    save_report(args.out/"report.json", result.stdout)
    if args.step == "prepare":
        produce(args, model)


def produce(args, model):
    from ...evidence_output import save_report
    from ...stage133bind.sandbox import libs
    from ..tdpins.compare import run
    from ..td.reports import require

    exe = (args.kit/"xumi").resolve(strict=True)
    tool = ["--ro-bind", exe, "/xumi", *libs([exe]), "--chdir", "/work",
            "--ro-bind", Path(__file__).resolve().with_suffix(".xum"), "/cascade.xum"]
    summary = {}
    for name in WINDOWS:
        for case in (*EDITS, "cut", "reverse"):
            work = args.out/"runs"/name/case
            work.mkdir(parents=True)
            first, second = EDITS.get(case, EDITS["base"])
            part = model/name/("full" if case in EDITS else case)
            proc = run(["--bind", work, "/work", *tool, "--ro-bind", part, "/data",
                        "/xumi", "implement", "/cascade.xum", "-P", f"FIRST={first}", "-P", f"SECOND={second}",
                        "--device-data", "/data", "--pins", "/data/pins.json", "--seed", "1",
                        "--out", "delivery"], work/"stderr.log")
            if proc.returncode:
                require(not (work/"delivery").exists(), "atomic rejection")
                outcome = proc.stderr.split(":",1)[0]
            else:
                require(json.loads(proc.stdout)["implementation"] == "native", "implementation")
                outcome = "native"
            summary[name+"-"+case] = outcome
            print(name, case, outcome, flush=True)
    save_report(args.out/"status.json", json.dumps(summary, indent=2)+"\n")


def main():
    from .compare import inputs

    cli = ArgumentParser(description=__doc__)
    steps = cli.add_subparsers(dest="step", required=True)
    for step in ("prepare","read","compare"):
        task = steps.add_parser(step)
        inputs(task)
        for name in ("training","owners", "kit" if step=="prepare" else "native"):
            task.add_argument("--"+name, required=True, type=Path)
        if step == "compare":
            task.add_argument("--vendor", required=True, type=Path)
            task.add_argument("--reencoded", type=Path)
    task = steps.add_parser("td")
    for name in ("td-root","license-dir","out"):
        task.add_argument("--"+name, type=Path, required=True)
    args = cli.parse_args()
    os.umask(0o077)
    args.out = args.out.resolve()
    if args.step == "prepare" and (args.kit/"revision.txt").read_text().strip() != REVISION:
        cli.error("wrong native revision")
    if args.step == "td" and any(args.out.is_relative_to(p.resolve()) for p in (args.td_root,args.license_dir)):
        cli.error("results must not be inside TD")
    args.out.mkdir()
    if args.step == "td":
        return collect(args)
    prepare(args)


if __name__ == "__main__":
    raise SystemExit(main())
