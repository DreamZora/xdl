"""Collect the additional selector controls without exposing TD to the generator."""
from argparse import ArgumentParser
from pathlib import Path
import json
import os

from ...evidence_output import save_report
from .compare import calibration, inputs, run, BRIDGE_REVISION, produce


def main():
    cli = ArgumentParser(description=__doc__)
    inputs(cli)
    cli.add_argument("--held", type=Path, required=True)
    cli.add_argument("--calibration", type=Path)
    cli.add_argument("--samples", type=Path)
    cli.add_argument("--relocate", nargs=4, type=Path)
    cli.add_argument("--kit", type=Path)
    cli.add_argument("--results", nargs=2, type=Path, metavar=("NATIVE", "VENDOR"))
    cli.add_argument("--locations", nargs=4, type=Path)
    cli.add_argument("--turns", type=Path)
    args = cli.parse_args()
    os.umask(0o077)
    out = args.out.resolve()
    out.mkdir()
    src = Path(__file__).resolve().parent.parent
    reader = calibration(args, src)
    reader.extend(["--ro-bind", src/"tdroutes/selection.py", "/selection.py",
                   "--ro-bind", src/"tdroutes/branches.py", "/branches.py",
                   "--ro-bind", src/"tdroutes/transfer.py", "/transfer.py",
                   "--ro-bind", src/"tddata/sites.py", "/sites.py",
                   "--ro-bind", args.held.resolve(), "/held"])
    if args.locations:
        reader.extend(["--ro-bind",src/"tdroutes/turn.py","/turn.py"])
        for name, path in zip(("turn","outputs","neighbor","distant"), args.locations, strict=True):
            reader.extend(["--ro-bind", path.resolve(), "/"+name])
        if args.turns:
            reader.extend(["--ro-bind", args.turns.resolve(), "/turns"])
    if bool(args.turns) != bool(args.calibration and args.locations):
        cli.error("turns must accompany calibration and locations")
    if args.calibration:
        if not args.samples or not args.relocate or bool(args.kit) == bool(args.results):
            cli.error("need samples, relocate and either a kit or prior results")
        if args.kit and (args.kit/"revision.txt").read_text().strip() != BRIDGE_REVISION:
            cli.error("unexpected kit")
        reader.extend(["--ro-bind", args.calibration.resolve(), "/calibration",
                       "--ro-bind", args.samples.resolve(), "/inputs",
                       "--ro-bind", src/"tddata/window.toml", "/window.toml"])
        for folder, path in zip(("adjacent", "far", "boundary", "moves"), args.relocate, strict=True):
            reader.extend(["--ro-bind", path.resolve(), "/"+folder])
    if args.results:
        if not args.calibration:
            cli.error("need original calibration")
        native, vendor = args.results
        reader.extend(["--ro-bind", native.resolve()/"runs", "/native",
                       "--ro-bind", vendor.resolve(), "/vendor"])
    else:
        area = out / ("model" if args.calibration else "inputs")
        area.mkdir()
        reader.extend(["--bind", area, "/model" if args.calibration else "/out"])
    action = run([*reader, "/usr/bin/python3", "-SB", "/selection.py"],
                 out/"audit.log")
    if action.returncode:
        raise ValueError("private selector check failed")
    save_report(out/"report.json", action.stdout)
    if args.calibration and not args.results:
        native = out/"runs"
        native.mkdir()
        jobs = [(name, value["pads"], "2402") for name,value in json.loads(action.stdout)["trials"].items()]
        produce(args.kit, src, native, jobs, lambda name: area/name)


if __name__ == "__main__":
    main()
