"""Only expose archived PNL and ADC inputs to the clock round-trip preparer."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ...evidence_output import save_report
from ..td.reports import require
from ..tdpins.compare import run
from .mesh import HERE, inspector


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("pilot", "others", "history", "out"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--reload", type=Path)
    parser.add_argument("--stable", type=Path)
    args = parser.parse_args()
    if args.stable and not args.reload:
        parser.error("--stable requires the first --reload")
    os.umask(0o077)
    args.out = args.out.resolve()
    args.out.mkdir()
    command = [*inspector(), "--ro-bind", HERE/"system_check.py", "/systems.py",
               "--ro-bind", HERE.parent/"tdroutes/same.py", "/same.py",
               "--ro-bind", HERE.parent/"tdroutes/audit.py", "/audit.py"]
    for name in ("yadan_blink", "hand_blink", "yadan_monitor"):
        case = name+"/default-1"
        source = args.others if name == "hand_blink" else args.pilot
        history = args.history/case/"inputs"
        command.extend(["--ro-bind", (source/case/"td/design.pnl").resolve(strict=True), "/plans/"+name,
                        "--ro-bind", (history/"top.adc").resolve(strict=True), "/pins/"+name])
        if args.reload:
            command.extend(["--ro-bind", (source/case/"td/design.bit").resolve(strict=True), "/images/"+name,
                            "--ro-bind", (source/case/"td.log").resolve(strict=True), "/logs/"+name,
                            "--ro-bind", (args.reload/name).resolve(strict=True), "/reload/"+name])
    if not args.reload:
        (args.out/"inputs").mkdir()
        command.extend(["--bind", args.out/"inputs", "/inputs"])
    elif args.stable:
        command.extend(["--ro-bind", args.stable.resolve(strict=True), "/stable"])
    else:
        (args.out/"second").mkdir()
        command.extend(["--bind", args.out/"second", "/second"])
    proc = run([*command, "/usr/bin/python3", "-SB", "/systems.py"], args.out/"check.log")
    if proc.stdout:
        save_report(args.out/"report.json", json.dumps(json.loads(proc.stdout), indent=2)+"\n")
    require(proc.returncode == 0, "inspect the clock replay report")


if __name__ == "__main__":
    main()
