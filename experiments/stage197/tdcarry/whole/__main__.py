"""Audit archived divider payloads without exposing the host or running a vendor tool."""
from argparse import ArgumentParser
import os
from pathlib import Path

from ....evidence import read_bytes
from ....evidence_output import save_report
from ...td.frames import CASES
from ...tdpins.compare import run

BASE = "310d2fcd09410567744f498b88a94664b4b589ae3097e64ff8c8633655b825d1"
ROOT = Path(__file__).resolve().parent
EDITS = ("base", "zero", "clock", "both", "one", "single", "restore")


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--archive", required=True, type=Path)
    cli.add_argument("--out", required=True, type=Path)
    args = cli.parse_args()
    archive = args.archive.resolve(strict=True)
    out = args.out.resolve()
    if out.parent != archive/"tdcarry" or not out.name.startswith("whole-"):
        cli.error("use a new whole-* directory inside the private tdcarry archive")
    if os.sched_getaffinity(0) != {3}:
        cli.error("run with taskset -c 3")
    os.umask(0o077)
    out.mkdir()
    cmd = ["--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
           "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64", "--chdir", "/tmp"]

    def mount(src, dst):
        if src.is_symlink() or not src.is_file():
            cli.error(f"missing regular input: {src}")
        cmd.extend(["--ro-bind", src.resolve(strict=True), "/"+dst])

    # The frozen report and independent TD reader must travel together.
    for src, name in (("td/frames.py", "frames.py"), ("tdcarry/evidence/b7a7f439/report.json", "frozen.json")):
        save_report(out/name, read_bytes(BASE, "experiments/stage197/"+src).decode())
        mount(out/name, name)
    mount(ROOT/"check.py", "check.py")
    current = archive/"tdcarry"
    for file, name in (("join-1/model/expanded/device.toml", "active"),
                       ("model-1/model/divider/device.toml", "initial"),
                       ("select-cal-3/model/divider/device.toml", "selectors"),
                       ("routing-extended-prepare-1/data/device.toml", "routes"),
                       ("editable-3/model/normal.toml", "editable")):
        mount(current/file, name+".toml")
    mount(archive/"tdpads/production/model/default/device.toml", "pads.toml")
    mount(current/"join-prod-1/revision.txt", "revision.txt")
    mount(current/"join-audit-1/report.json", "observed.json")
    for case in EDITS:
        for file in ("image.bit", "circuit.json", "layout.json", "report.json"):
            mount(current/"join-prod-1/expanded"/case/"delivery"/file, case+"/"+file)
        mount(current/"join-plans-2/inputs"/(case+".pnl"), case+"/requested.pnl")
        mount(current/"join-td-1"/case/"td/check.pnl", case+"/check.pnl")
        mount(current/"join-td-1"/case/"td/design.bit", case+"/reference.bit")
    for design, strategy, seed in CASES:
        sample = archive/"td/20270101-066b90fb"/design/f"{strategy}-{seed}"/"td/design.bit"
        mount(sample, f"archive/{design}/{strategy}-{seed}.bit")
    result = run([*cmd, "/usr/bin/python3", "-SB", "/check.py"], out/"private.log")
    save_report(out/"report.json", result.stdout)
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
