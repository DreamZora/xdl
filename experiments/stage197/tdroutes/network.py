"""Exercise an unchanged EG4 observation network with different endpoint bindings."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ...evidence_output import save_report
from ...stage133bind.sandbox import libs
from ..td.reports import require
from ..tdpins.compare import run
from ..tddata.boards import PILOT, OTHERS, RESERVE, FRESH
from ..tddata.__main__ import LABELS
from .cascade import WINDOWS, EDITS, REVISION
from .compare import calibration, inputs


OLD = ("local","east","spine","column")
NEW = {"straight": ("x3y54","x6y54"), "turn": ("x3y52","x5y54"),
       "across": ("x6y53","x10y54"), "return": ("x7y55","x3y53")}
CASES = {k:WINDOWS[k][:2] for k in OLD} | NEW
RECOVERY = "5d18ae94cf138028131baa84a79f0d9fd7692f345f790bcbe3478fff861e0e2c"
SEPARATE = "2eb75652997221f930c2c45301c2797466581a9002253d86cfbf919cf41f3574"


def td(args):
    from .cascade import verilog, PINS
    from ..tdhalves.__main__ import build
    extra = "".join(f"set_pin_assignment {{{pin}}} {{LOCATION=P{PINS[pin]}; IOSTANDARD=LVCMOS33;}}\n"
                    for pin in "efg")
    for name, (start, end) in NEW.items():
        pins = (extra + "set_inst_assignment {producer} {location = "+start+"z0;}\n"
                + "set_inst_assignment {consumer} {location = "+end+"z1;}\n")
        for label, pair in EDITS.items():
            if build(args, args.out/name/label, verilog(False, *pair), pins, False):
                return 1
    return 0


def native(args, work, source=None):
    exe = (args.kit/"xumi").resolve(strict=True)
    cmd = ["--ro-bind", exe, "/xumi", *libs([exe]), "--chdir", "/work"]
    if source is None:
        source = work
        model = work/"package"
        model.mkdir()
        packed = run(["--bind", model, "/work", *cmd, "--ro-bind", source/"data", "/device",
                      "/xumi", "device", "compile", "/device", "--out", "compiled"], work/"compile.log")
        require(packed.returncode == 0, "network compile")
    model = source/"package"
    result = {}
    for name in CASES:
        stats = result[name] = {}
        for label, (first, second) in EDITS.items():
            run_dir = work/"runs"/name/label
            run_dir.mkdir(parents=True)
            output = run(["--bind", run_dir, "/work", *cmd, "--ro-bind", model/"compiled", "/device",
                          "--ro-bind", Path(__file__).with_name("cascade.xum").resolve(), "/design.xum",
                          "--ro-bind", source/"bindings"/(name+".json"), "/pins.json",
                          "/xumi", "implement", "/design.xum", "-P", f"FIRST={first}",
                          "-P", f"SECOND={second}", "--pins", "/pins.json", "--device-data",
                          "/device", "--seed", "1", "--out", "delivery"], run_dir/"stderr.log")
            if output.returncode:
                require(output.returncode == 1 and "E_IMPLEMENT:" in output.stderr
                        and not (run_dir/"delivery").exists(), "unexpected implementation failure")
                stats[label] = "rejected"
            else:
                require(json.loads(output.stdout)["implementation"] == "native", "implementation")
                stats[label] = "delivered"
        print(name, stats, flush=True)
    save_report(work/"status.json", json.dumps(result, indent=2)+"\n")


def main():
    cli = ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="action", required=True)
    c = sub.add_parser("td")
    for param in ("td-root","license-dir","out"):
        c.add_argument("--"+param, required=True, type=Path)
    replay = sub.add_parser("recover")
    for param in ("kit","original","out"):
        replay.add_argument("--"+param, required=True, type=Path)
    for action in ("prepare","read","match","compare"):
        s = sub.add_parser(action)
        inputs(s)
        for param in ("training","owners", "kit" if action=="prepare" else "production"):
            s.add_argument("--"+param, required=True, type=Path)
        s.add_argument("--lessons", type=Path, nargs=4, required=True)
        s.add_argument("--special", type=Path)
        if action in ("match","compare"):
            s.add_argument("--controls", type=Path, nargs=2, required=True)
        if action == "compare":
            s.add_argument("--reencoded", type=Path, required=True)
    args = cli.parse_args()
    os.umask(0o077)
    args.out = args.out.resolve()
    if args.action == "td" and any(args.out.is_relative_to(p.resolve()) for p in (args.td_root,args.license_dir)):
        cli.error("keep outputs outside TD")
    args.out.mkdir()
    if args.action == "td":
        return td(args)
    if args.action == "recover":
        revision = (args.kit/"revision.txt").read_text().strip()
        require(revision in (RECOVERY, SEPARATE), "recovery revision")
        save_report(args.out/"revision.txt", revision+"\n")
        return native(args, args.out, args.original.resolve())
    src = Path(__file__).resolve().parent.parent
    reader = calibration(args, src)
    if args.special:
        reader.extend(["--ro-bind", args.special.resolve()/"model/alignment.json", "/alignment.json"])
    for key, code in [("sites","tddata/sites"),("predict","tddata/predict"),("chain","tdroutes/cascade"),
                      ("audit_chain","tdroutes/cascade_check"),("grid","tdroutes/grid")]:
        reader.extend(["--ro-bind", src/(code+".py"), "/"+key+".py"])
    for filename, content in (("tables",LABELS),("cases", CASES)):
        save_report(args.out/(filename+".json"), json.dumps(content)+"\n")
        reader.extend(["--ro-bind", args.out/(filename+".json"), "/"+filename+".json"])
    reader.extend(["--ro-bind", args.training.resolve(), "/training",
                   "--ro-bind", args.owners.resolve()/"model/inferred.json", "/inferred.json",
                   "--ro-bind", src/"tddata/window.toml", "/window.toml"])
    for root, cases in zip(args.lessons, (PILOT, OTHERS, RESERVE, FRESH), strict=True):
        for case in cases:
            reader.extend(["--ro-bind", (root/case/"td/design.pnl").resolve(), "/training-plans/"+case])
    if args.action != "prepare":
        reader.extend(["--ro-bind", args.production.resolve()/"runs", "/runs"])
    if args.action in ("match","compare"):
        for name in CASES:
            reader.extend(["--ro-bind", args.controls[int(name in NEW)].resolve()/name, "/controls-td/"+name])
    if args.action == "compare":
        reader.extend(["--ro-bind", args.reencoded.resolve(), "/reencoded"])
    result = run([*reader, "--bind", args.out, "/out", "/usr/bin/python3", "-SB", "/grid.py", args.action],
                 args.out/"audit.log")
    if result.stdout:
        save_report(args.out/"report.json", result.stdout)
    require(result.returncode == 0, "see private grid audit.log")
    if args.action == "prepare":
        require((args.kit/"revision.txt").read_text().strip() == (RECOVERY if args.special else REVISION),
                "revision")
        native(args, args.out)


if __name__ == "__main__":
    raise SystemExit(main())
