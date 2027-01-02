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
    cli.add_argument("--choice", type=Path, metavar="EDIT", help="route freely; supply original TD edits")
    cli.add_argument("--reference", type=Path, help="prior specified-route 2345 native delivery")
    cli.add_argument("--boards", type=Path, nargs=5, metavar=("PILOT", "OTHERS", "RESERVE", "FRESH", "SERIAL"))
    cli.add_argument("--fields", type=Path, help="local LUT offsets for checking selector ownership")
    cli.add_argument("--learn", type=Path, nargs=4, metavar=("PILOT", "OTHERS", "RESERVE", "FRESH"))
    cli.add_argument("--challenge", type=Path, nargs=3, metavar=("LEARNED", "SERIAL", "SWITCHES"))
    cli.add_argument("--separate", type=Path, help="with --learn: fixed codebook; with --challenge: fresh designs")
    cli.add_argument("--conductors", type=Path, nargs=4, metavar=("EXTENDED", "SCORE", "SERIAL", "SWITCHES"))
    cli.add_argument("--boundary", type=Path)
    cli.add_argument("--coverage", type=Path, nargs=3, metavar=("MODEL", "CONTROLS", "CONSTANTS"))
    cli.add_argument("--new-designs", type=Path)
    cli.add_argument("--idle", action="store_true", help="check unoccupied tile positions on the training group")
    cli.add_argument("--ownership", action="store_true")
    cli.add_argument("--review", type=Path, nargs=2, metavar=("ORIGINAL", "HELD"))
    cli.add_argument("--gaps", action="store_true")
    cli.add_argument("--trees", type=Path, help="fixed clock comparison directory")
    cli.add_argument("--taps", nargs=2, type=Path, metavar=("PRIMARY", "REST"))
    cli.add_argument("--columns", type=Path, help="prior physical field model")
    cli.add_argument("--alignment", type=Path, nargs=2, metavar=("FIT","NEW"))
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
    if args.choice:
        if not args.turns or not args.reference:
            cli.error("choice requires turns and the original specified route")
        reader.extend(["--ro-bind", src/"tdroutes/choice.py", "/choice.py"])
    elif args.reference:
        cli.error("reference requires choice")
    audit_modes = sum(map(bool, (args.boards, args.learn, args.challenge)))
    if args.conductors and not (args.separate and args.learn):
        cli.error("conductors requires learn and separate")
    if args.coverage and not (args.learn or (args.challenge and args.separate and args.boundary)):
        cli.error("coverage requires training layouts or the three test groups")
    if args.new_designs and not (args.challenge and args.coverage):
        cli.error("new designs require a coverage check")
    if args.idle and not (args.coverage and args.learn):
        cli.error("idle requires the coverage training group")
    if args.ownership and not (args.coverage and args.learn and not args.idle):
        cli.error("ownership requires the original coverage training group")
    if args.review and not (args.new_designs and args.coverage):
        cli.error("review requires the original coverage tests")
    if args.gaps and not args.review:
        cli.error("gaps requires the 156 original placement controls")
    if args.trees and not (args.gaps and not args.columns):
        cli.error("trees requires the original gaps comparison")
    if args.taps and not args.trees:
        cli.error("taps requires the 156 original layouts and 40 buffered controls")
    if args.columns and not (args.coverage and (args.learn or (args.review and args.alignment))):
        cli.error("columns requires calibration or the full coverage group with alignment")
    if args.alignment and not (args.columns and args.review):
        cli.error("alignment requires columns and review")
    if args.boundary and not (args.conductors or args.coverage):
        cli.error("boundary requires conductors")
    if args.separate and not (args.learn or args.challenge):
        cli.error("separate requires learn or challenge")
    if audit_modes and not (audit_modes == 1 and args.turns and args.kit and args.fields and not args.choice):
        cli.error("boards require the turn controls, kit and fields, without choice")
    if args.fields and not audit_modes:
        cli.error("fields require boards")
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
    if args.boards:
        from .board_check import compare
        return compare(args, reader, src, out)
    if args.coverage:
        from .coverage_run import coverage
        return coverage(args, reader, src, out)
    if args.learn or args.challenge:
        from .board_check import extend
        return extend(args, reader, src, out)
    if args.results:
        if not args.calibration:
            cli.error("need original calibration")
        native, vendor = args.results
        reader.extend(["--ro-bind", native.resolve()/"runs", "/native",
                       "--ro-bind", vendor.resolve(), "/vendor"])
    elif not args.choice:
        area = out / ("model" if args.calibration else "inputs")
        area.mkdir()
        reader.extend(["--bind", area, "/model" if args.calibration else "/out"])
    if args.choice:
        return choices(args, reader, src, out)
    action = run([*reader, "/usr/bin/python3", "-SB", "/selection.py"], out/"audit.log")
    if action.returncode:
        raise ValueError("private selector check failed")
    save_report(out/"report.json", action.stdout)
    if args.calibration and not args.results:
        native = out/"runs"
        native.mkdir()
        jobs = [(name, value["pads"], "2402") for name,value in json.loads(action.stdout)["trials"].items()]
        produce(args.kit, src, native, jobs, lambda name: area/name)


def choices(args, reader, src, out):
    def audit(mounts, log):
        result = run([*mounts, "/usr/bin/python3", "-SB", "/choice.py"], out/log)
        if result.returncode:
            raise ValueError("free routing audit failed; inspect " + log)
        return result.stdout

    if args.kit:
        model = out/"model"
        model.mkdir()
        plan = audit([*reader, "--bind", model, "/model"], "prepare.log")
        save_report(out/"plan.json", plan)
        native = out/"runs"
        native.mkdir()
        rows = json.loads(plan)["trials"]
        jobs = [(name, row["pads"], str(row["table"])) for name, row in rows.items()]
        produce(args.kit, src, native, jobs, lambda name: model/rows[name]["graph"])
        export = out/"sources"
        export.mkdir()
        reader.extend(["--bind", export, "/export", "--ro-bind", native, "/native"])
    reader.extend(["--ro-bind", args.choice.resolve(), "/edit",
                   "--ro-bind", args.reference.resolve(), "/reference"])
    save_report(out/"report.json", audit(reader, "audit.log"))


if __name__ == "__main__":
    main()
