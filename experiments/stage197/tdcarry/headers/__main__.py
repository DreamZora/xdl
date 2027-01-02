"""Run only on the authorized, offline TD comparison host under its session lock."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ....evidence_output import save_report
from ...td.reports import require
from ...tdclock.mesh import inspector
from ...tdpins.compare import run
from ..joint import mount
from ..transport import options


def main():
    parser = ArgumentParser(description=__doc__)
    for key in ("td-root", "license-dir", "archive", "out"):
        parser.add_argument("--"+key, type=Path, required=True)
    args = parser.parse_args()
    require(os.sched_getaffinity(0) == {3}, "CPU 3")
    os.umask(0o077)
    root = args.archive/"tdcarry"
    require(args.out.parent.resolve() == root.resolve() and args.out.name.startswith("headers-"),
            "separate private archive")
    args.out.mkdir()
    args.design = "base"
    args.group = "time"
    args.inputs = root/"join-plans-2/inputs"
    for case, value in (("on", "on"), ("off", "off"), ("restore", "on")):
        require(options.run(args, case, "set_param bitgen time_info "+value) == 0, case)
    compare(root, args.out)


def compare(root, output):
    command = inspector()
    for script in ("audit", "properties"):
        mount(command, Path(options.__file__).with_name(script+".py"), script+".py")
    mount(command, Path(__file__).with_name("check_words.py"), "check_words.py")
    cases = {name: output/name for name in ("on", "off", "restore")}
    for group, name in (("version", "original"), ("version", "va5"), ("pads", "pulldown")):
        cases[group+"/"+name] = root/("transport-cmd-"+group+"-1")/name
    for name, source in cases.items():
        for path in ("sample.json", "td.log", "flow.tcl", "td/check.pnl", "td/design.bit"):
            mount(command, source/path, name+"/"+path)
    proc = run([*command, "/usr/bin/python3", "-SB", "/check_words.py"], output/"check.log")
    require(proc.returncode == 0, "word comparison")
    save_report(output/"report.json", json.dumps(json.loads(proc.stdout), indent=2)+"\n")


if __name__ == "__main__":
    main()
