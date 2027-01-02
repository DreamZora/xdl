"""Collect independent input-pad permutations in private offline TD projects."""
import argparse
import json
import os
from pathlib import Path
from time import monotonic_ns

from ...evidence_output import save_report
from ..td.__main__ import execute
from ..tdtruth.__main__ import HERE as TRUTH


def collect(args, name, table, order, *, location=None, output=10):
    root = args.out / name
    work = root / "td"
    work.mkdir(parents=True)
    save_report(root / "probe.v", f"`define TABLE 16'h{table}\n" + (TRUTH / "probe.v").read_text())
    place = "" if location is None else "set_inst_assignment {element} {location = "+location+";}\n"
    save_report(root / "truth.adc", "".join(
        f"set_pin_assignment {{{pin}}} {{LOCATION=P{pad}; IOSTANDARD=LVCMOS33;}}\n"
        for pin, pad in zip("abcdy", (*order, output), strict=True)) + place)
    save_report(root / "flow.tcl", (TRUTH / "flow.tcl").read_text()
                + (TRUTH.parent / "tddata/routes.tcl").read_text())
    mounts = ["--bind", work, "/work", "--chdir", "/work",
              "--ro-bind", "/usr/bin", "/usr/bin", "--ro-bind", "/usr/lib", "/usr/lib",
              "--ro-bind", "/usr/lib64", "/usr/lib64", "--symlink", "usr/bin", "/bin",
              "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
              "--ro-bind", args.td_root, "/opt/td", "--ro-bind", args.license_dir, "/opt/td/license"]
    for f in ("flow.tcl", "probe.v", "truth.adc"):
        mounts.extend(["--ro-bind", root/f, "/work/"+f])
    sample = dict(case=name, steps=[])
    status = execute(root, sample, "td", mounts, ["/opt/td/bin/td.sh", "-b", "flow.tcl"],
                     monotonic_ns() + 120_000_000_000)
    save_report(root / "sample.json", json.dumps(sample, indent=2) + "\n")
    print(name, "TD exit", status, flush=True)
    return status


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("td-root", "license-dir", "out"):
        cli.add_argument("--" + name, type=Path, required=True)
    cli.add_argument("--group", choices=("calibration", "validation", "new"), required=True)
    args = cli.parse_args()
    if any(args.out.resolve().is_relative_to(p.resolve()) for p in (args.td_root, args.license_dir)):
        cli.error("keep results outside TD")
    os.umask(0o077)
    args.out.mkdir()
    orders = dict(first="2345", ab="3245", cd="2354")
    if args.group == "calibration":
        cases = [(name, "0962", order) for name, order in orders.items()]
    elif args.group == "validation":
        cases = [("both", "0962", "3254"), ("restore", "0962", "2345")]
        cases.extend(("other_"+name, "A6C5", order) for name, order in dict(orders, both="3254").items())
    else:
        cases = [("new_"+name, "8963", order) for name, order in dict(orders, both="3254").items()]
        cases.append(("rollback", "0962", "2345"))
    for case in cases:
        if collect(args, *case):
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
