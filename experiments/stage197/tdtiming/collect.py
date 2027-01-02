"""Collect additional user reports only after the archived flow closes its timing trace."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path
from time import monotonic_ns

from ...evidence_output import save_report
from ..td.__main__ import HERE, STRATEGIES, execute
from ..td.reports import require


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("td-root", "license-dir", "archive", "out"):
        parser.add_argument("--"+name, required=True, type=Path)
    parser.add_argument("--step", choices=("inventory", "detailed"), required=True)
    args = parser.parse_args()
    os.umask(0o077)
    require(all(not args.out.resolve().is_relative_to(path.resolve())
                for path in (args.td_root, args.license_dir, args.archive)), "private output path")
    work = args.out/"td"
    work.mkdir(parents=True)
    source = (args.archive/"yadan_blink/default-1/inputs").resolve(strict=True)
    public = Path(__file__).resolve().parent
    flow = (HERE/"flow.tcl").read_text() + "\nwrite_pnl design.pnl -cro -v\n"
    flow += (public/(args.step+".tcl")).read_text()
    save_report(args.out/"flow.tcl", flow)
    mounts = ["--bind", work, "/work", "--chdir", "/work",
              "--ro-bind", "/usr/bin", "/usr/bin", "--ro-bind", "/usr/lib", "/usr/lib",
              "--ro-bind", "/usr/lib64", "/usr/lib64", "--symlink", "usr/bin", "/bin",
              "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
              "--ro-bind", args.td_root, "/opt/td", "--ro-bind", args.license_dir, "/opt/td/license",
              "--ro-bind", args.out/"flow.tcl", "/work/flow.tcl"]
    for ext in ("v", "sdc", "adc"):
        mounts.extend(["--ro-bind", source/("top."+ext), "/work/top."+ext])
    syn, phy = STRATEGIES["default"]
    for key, value in dict(SYN=syn, PHY=phy, SEED="1", GRADE="NA", MODEL="yadan_blink").items():
        mounts.extend(["--setenv", key, value])
    sample = dict(step=args.step, steps=[])
    code = execute(args.out, sample, "td", mounts, ["/opt/td/bin/td.sh", "-b", "flow.tcl"],
                   monotonic_ns() + 180_000_000_000)
    save_report(args.out/"sample.json", json.dumps(sample, indent=2)+"\n")
    print(args.step, "TD exit", code)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
