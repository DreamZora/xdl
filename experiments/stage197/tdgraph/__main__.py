"""Collect the named TD reports in a private offline namespace."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path
from time import monotonic_ns

from ...evidence_output import save_report
from ..td.__main__ import execute
from ..tdtruth.__main__ import HERE as TRUTH, MASKS


def main():
    cli = ArgumentParser(description=__doc__)
    for name in ("td-root", "license-dir", "out"):
        cli.add_argument("--" + name, type=Path, required=True)
    args = cli.parse_args()
    if any(args.out.resolve().is_relative_to(p.resolve()) for p in (args.td_root, args.license_dir)):
        cli.error("use a new private directory separate from installation and license")
    os.umask(0o077)
    root = args.out
    root.mkdir()
    work = root / "td"
    work.mkdir()
    save_report(root / "probe.v", f"`define TABLE 16'h{MASKS['first']}\n" + (TRUTH / "probe.v").read_text())
    flow = (TRUTH / "flow.tcl").read_text()
    save_report(root / "flow.tcl", flow + """
write_pnl design.pnl -cro -v
routing_resource_check -dump_dr_graph -ll x0y41 -ur x2y59
routing_resource_check -dump_dr_graph -ll x0y0 -ur x40y71
""")
    mounts = ["--bind", work, "/work", "--chdir", "/work",
              "--ro-bind", "/usr/bin", "/usr/bin", "--ro-bind", "/usr/lib", "/usr/lib",
              "--ro-bind", "/usr/lib64", "/usr/lib64", "--symlink", "usr/bin", "/bin",
              "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
              "--ro-bind", args.td_root, "/opt/td", "--ro-bind", args.license_dir, "/opt/td/license",
              "--ro-bind", root / "flow.tcl", "/work/flow.tcl",
              "--ro-bind", root / "probe.v", "/work/probe.v",
              "--ro-bind", TRUTH / "truth.adc", "/work/truth.adc"]
    sample = dict(case="graph", steps=[])
    code = execute(root, sample, "td", mounts, ["/opt/td/bin/td.sh", "-b", "flow.tcl"],
                   monotonic_ns() + 180_000_000_000)
    save_report(root / "sample.json", json.dumps(sample, indent=2) + "\n")
    print("TD graph collection exit", code)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
