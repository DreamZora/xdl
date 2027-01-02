"""Check the real selection and occupancy behind the residual clock-related words."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ....evidence_output import save_report
from ...td.reports import require
from ...tddata.boards import SERIAL, SWITCHES, SELECTORS, BOUNDARY, ROUTING, OWNERSHIP, SPECIAL
from ...tdpins.compare import run
from ...tdroutes.divider.__main__ import mounts
from ..joint import mount, CASES


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--archive", type=Path, required=True)
    cli.add_argument("--combined", type=int, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--prepare", action="store_true")
    cli.add_argument("--delivered", type=int, help="cross-check after adding selectors")
    args = cli.parse_args()
    args.archive = args.archive.resolve(strict=True)
    carry = args.archive/"tdcarry"
    args.out = args.out.resolve()
    require(args.out.parent == carry and args.out.name.startswith("whole-"), "private output")
    require(os.sched_getaffinity(0) == {3}, "taskset -c 3")
    os.umask(0o077)
    args.out.mkdir()
    args.passes = True
    args.action = main
    args.extended = carry/"routing-verify-1"
    cmd = mounts(args)
    here = Path(__file__).resolve().parent
    merged = carry/f"connected-{args.combined}"
    mount(cmd, here/"check.py", "prior.py")
    for name in ("scope", "classify", "clocks"):
        mount(cmd, here/(name+".py"), name+".py")
    for name in ("access", "reader", "fixtures", "inferred"):
        mount(cmd, here.parents[1]/"tdclock"/(name+".py"), name+".py")
    mount(cmd, here.parents[1]/"tdroutes/divider/read.py", "routes.py")
    mount(cmd, args.archive/"tdclock/5db6a3ee/training.json", "controls.json")
    mount(cmd, args.archive/"tdclock/217761e7/constants.json", "constants.json")
    mount(cmd, merged/"revision.txt", "revision.txt")
    mount(cmd, merged/"data/device.toml", "combined.toml")
    for key, group in (("x2y3","pair"), ("x3y2","x3y2-12"), ("x19y30","x19y30-12")):
        folder = "clk-mux-td-1" if group == "pair" else "clk-mux-td-2"
        for i in range(4):
            for file in ("check.pnl", "design.bit"):
                mount(cmd, args.archive/"tdroutes"/folder/f"{group}-{i}"/"td"/file, f"samples/{key}/{i}/{file}")
    if args.prepare:
        proc = run([*cmd, "--bind", args.out, "/new", "/usr/bin/python3", "-SB", "/clocks.py",
                    "prepare"], args.out/"private.log")
        save_report(args.out/"report.json", proc.stdout)
        require(proc.returncode == 0, "clock preparation")
        return
    for case in CASES:
        for file in ("check.pnl", "design.bit"):
            mount(cmd, carry/"join-td-1"/case/"td"/file, case+"/"+file)
        for file in ("report.json", "layout.json", "image.bit", "circuit.json"):
            mount(cmd, merged/case/"delivery"/file, case+"/"+file)
    if args.delivered is not None:
        updated = carry/f"connected-{args.delivered}"
        mount(cmd, updated/"data/device.toml", "updated.toml")
        mount(cmd, updated/"revision.txt", "updated-revision.txt")
        for case in CASES:
            for file in ("report.json", "layout.json", "image.bit", "circuit.json"):
                mount(cmd, updated/case/"delivery"/file, f"updated/{case}/{file}")
    selected = []
    for folder, cases in (("serial-78ce7a43", SERIAL), ("switches-b1f8e2f2", SWITCHES),
                          ("selectors-7aa78a44", SELECTORS), ("boundary-730dd1cb", BOUNDARY),
                          ("routing-c12d9068", ROUTING), ("ownership-99b982b4", OWNERSHIP),
                          ("special-28e455b1", SPECIAL)):
        for name in cases:
            src = args.original/folder/name/"td"
            mount(cmd, src/"design.pnl", f"history/{name}.pnl")
            mount(cmd, src/"design.bit", f"history/{name}.bit")
            selected.append(name)
    save_report(args.out/"files.json", json.dumps(selected))
    mount(cmd, args.out/"files.json", "files.json")
    proc = run([*cmd, "/usr/bin/python3", "-SB", "/clocks.py"], args.out/"private.log")
    save_report(args.out/"report.json", proc.stdout)
    require(proc.returncode == 0, "clock audit")


if __name__ == "__main__":
    main()
