"""Run the explicitly authorized, offline single-slice TD control."""
import argparse
import json
import os
from pathlib import Path
import shutil
from time import monotonic_ns

from ...evidence_output import save_report
from ..td.__main__ import execute

HERE = Path(__file__).resolve().parent
MASKS = dict(first="0962", single="0D62", other="0C2D", inverse="F69D", restore="0962")


def collect(args, case):
    out = args.out / case
    out.mkdir()
    work = out / "td"
    work.mkdir()
    save_report(out / "probe.v", f"`define TABLE 16'h{MASKS[case]}\n" + (HERE / "probe.v").read_text())
    mounts = ["--bind", work, "/work", "--chdir", "/work",
              "--ro-bind", "/usr/bin", "/usr/bin", "--ro-bind", "/usr/lib", "/usr/lib",
              "--ro-bind", "/usr/lib64", "/usr/lib64", "--symlink", "usr/bin", "/bin",
              "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
              "--ro-bind", args.td_root, "/opt/td", "--ro-bind", args.license_dir, "/opt/td/license"]
    for name in ("flow.tcl", "truth.adc"):
        shutil.copyfile(HERE / name, out / name)
    for name in ("probe.v", "flow.tcl", "truth.adc"):
        mounts += ["--ro-bind", out / name, "/work/" + name]
    sample = dict(case=case, steps=[])
    code = execute(out, sample, "td", mounts, ["/opt/td/bin/td.sh", "-b", "flow.tcl"],
                   monotonic_ns() + 120_000_000_000)
    save_report(out / "sample.json", json.dumps(sample, indent=2) + "\n")
    print(case, "TD exit", code, flush=True)
    return code


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--td-root", type=Path, required=True)
    cli.add_argument("--license-dir", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--inspect", action="store_true", help="run only the first table")
    args = cli.parse_args()
    if any(args.out.resolve().is_relative_to(p.resolve()) for p in (args.td_root, args.license_dir)):
        cli.error("keep outputs outside the installation and authorization")
    os.umask(0o077)
    args.out.mkdir()
    for case in (["first"] if args.inspect else MASKS):
        if collect(args, case):
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
