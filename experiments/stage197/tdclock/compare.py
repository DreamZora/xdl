"""Offline comparisons, only self-authored controls and specified archives."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ...evidence_output import save_report
from ..tdpins.compare import run
from ..tddata.__main__ import LABELS

HERE = Path(__file__).resolve().parent


def main():
    parser = ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    shared = ("original","fields","controls","history")
    for key, inputs in (("cross", ("first","cross","codes","controls")),
                        ("access", ("codes", *shared)),
                        ("displacement", ("codes","reserve", *shared)),
                        ("entries", ("codes","reserve","fresh", *shared)),
                        ("serial", ("codes","reserve","fresh","serial","kit", *shared)),
                        ("train", ("first","train","original","fields")),
                        ("verify", ("test","prediction","kit")),
                        ("inferred", ("behavior","unpacked", *shared)),
                        ("constant", ("first","constant","both","test","complete","third",*shared))):
        cli = actions.add_parser(key)
        for field in ("out", *inputs):
            cli.add_argument("--"+field, type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    out = args.out.resolve()
    out.mkdir()
    data = HERE.parent/"tddata"
    reader = ["--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
              "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
              "--bind", out, "/prepared", "--chdir", "/tmp"]
    files = dict(sites="sites", check="check", predict="predict", projection="compare",
                 readback="../tdtruth/readback", frames="../td/frames", workloads="workloads",
                 native="native", reader="../tdclock/reader", fixtures="../tdclock/fixtures")
    for name, source in files.items():
        reader.extend(["--ro-bind", (data/(source+".py")).resolve(), "/"+name+".py"])
    save_report(out/"tables.json", json.dumps(LABELS)+"\n")
    reader.extend(["--ro-bind", out/"tables.json", "/tables.json"])
    if args.action in ("train","inferred","constant","access","displacement","entries","serial"):
        original = args.original.resolve()
        reader.extend(["--ro-bind", original/"package/inventory/td.log", "/package/td.log",
                       "--ro-bind", original/"train-7e3453f5", "/training",
                       "--ro-bind", args.fields.resolve(), "/tables-10.json"])
        if args.action=="train":
            reader.extend(["--ro-bind", args.first.resolve(), "/first",
                           "--ro-bind", args.train.resolve(), "/train"])
        else:
            from ..tddata.boards import PILOT, OTHERS, RESERVE, FRESH, SERIAL
            cases = PILOT+OTHERS
            if args.action in ("displacement","entries","serial"):
                cases += RESERVE
            if args.action in ("entries","serial"):
                cases += FRESH
            if args.action == "serial":
                cases += SERIAL
                reader.extend(["--ro-bind", HERE/"fields.toml","/part"])
            save_report(out/"cases.json", json.dumps(cases)+"\n")
            reader.extend(["--ro-bind", HERE/"inferred.py", "/inferred.py",
                           "--ro-bind", out/"cases.json", "/cases.json",
                           "--ro-bind", args.controls.resolve(), "/controls.json"])
            if args.action in ("access","displacement","entries","serial"):
                reader.extend(["--ro-bind", HERE/"access.py", "/access.py",
                               "--ro-bind", args.codes.resolve(), "/codes.json"])
                inputs = ()
            elif args.action=="constant":
                reader.extend(["--ro-bind", HERE/"constant.py", "/constant.py"])
                inputs = ("first","constant","both","test","complete","third")
            else:
                inputs = ("behavior","unpacked")
            for field in inputs:
                reader.extend(["--ro-bind", getattr(args,field).resolve(), "/"+field])
            for case in cases:
                if case in FRESH or case in SERIAL:
                    folder = args.fresh if case in FRESH else args.serial
                    reader.extend(["--ro-bind", folder.resolve()/case, "/boards/"+case])
                    continue
                new = original/("pilot-eede0e55" if case in PILOT else "others-eede0e55")
                if case in RESERVE:
                    new = args.reserve.resolve()
                reader.extend(["--ro-bind", new/case, "/boards/"+case,
                               "--ro-bind", args.history.resolve()/case/"td/design.bit", "/history/"+case])
        for key in ("first", *(f"plane{i}" for i in range(5))):
            reader.extend(["--ro-bind", original/"labels"/key, "/planes/"+key])
    elif args.action == "verify":
        reader.extend(["--ro-bind", args.test.resolve(), "/test",
                       "--ro-bind", args.prediction.resolve(), "/prediction.json",
                       "--ro-bind", HERE/"fields.toml", "/part"])
    elif args.action=="cross":
        reader.extend(["--ro-bind", HERE/"inferred.py", "/inferred.py",
                       "--ro-bind", HERE/"constant.py", "/constant.py",
                       "--ro-bind", args.first.resolve(), "/first",
                       "--ro-bind", args.cross.resolve(), "/cross",
                       "--ro-bind", args.codes.resolve(), "/codes.json",
                       "--ro-bind", args.controls.resolve(), "/controls.json"])
    script = "/constant.py" if args.action in ("constant","cross") else "/reader.py"
    if args.action in ("access","displacement","entries","serial"):
        script = "/access.py"
    p = run([*reader, "/usr/bin/python3", "-SB", script, args.action], out/"read.log")
    save_report(out/"report.json", p.stdout)
    if args.action == "serial" and p.stdout:
        from .serial import native_controls
        stats = native_controls(args, out, cases)
        save_report(out/"native.json", json.dumps(stats,indent=2)+"\n")
        if stats["mismatches"]:
            return 1
    if not p.returncode and args.action=="verify":
        from .events import inspect
        save_report(out/"events.json", json.dumps(inspect(args,out),indent=2)+"\n")
    return p.returncode


if __name__ == "__main__":
    raise SystemExit(main())
