"""Observe public batch capabilities on the local licensed installation."""
import argparse
import json
import os
from pathlib import Path
import shutil
from time import monotonic_ns

from ...evidence_output import save_report
from ..td.__main__ import execute
from ..tdtruth.__main__ import HERE as TRUTH, MASKS

HERE = Path(__file__).resolve().parent
LABELS = dict(plane0="5C37", plane1="6F04", plane2="0E9A", plane3="76E2", plane4="8962")
UNSEEN = dict(v1="A6C5", v2="3F65", v3="DC10", v4="62D9", v5="C271", v6="83B2", v7="F0A7")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("td-root", "license-dir", "out"):
        cli.add_argument("--"+name, type=Path, required=True)
    cli.add_argument("--flow", choices=("inventory", "resources", "routes", "window", "planes"), default="inventory")
    args = cli.parse_args()
    if any(args.out.resolve().is_relative_to(p.resolve()) for p in (args.td_root, args.license_dir)):
        cli.error("keep results outside TD")
    os.umask(0o077)
    args.out.mkdir()
    cases = {"routes": ("first", "single", "restore"), "window": ("first",),
             "planes": ("first", *LABELS, *UNSEEN, "restore")}
    tables = MASKS | LABELS | UNSEEN
    for name in cases.get(args.flow, ("inventory",)):
        root = args.out / name
        work = root / "td"
        work.mkdir(parents=True)
        files = ["flow.tcl"]
        tcl = "import_device eagle_s20.db -package EG4S20NG88 -speed NA\n"
        if args.flow in cases:
            tcl = (TRUTH / "flow.tcl").read_text()
            save_report(root / "probe.v", f"`define TABLE 16'h{tables[name]}\n" + (TRUTH / "probe.v").read_text())
            shutil.copyfile(TRUTH / "truth.adc", root / "truth.adc")
            files.extend(["probe.v", "truth.adc"])
        script = "routes" if args.flow == "planes" else args.flow
        save_report(root / "flow.tcl", tcl + (HERE / (script + ".tcl")).read_text())
        mounts = ["--bind", work, "/work", "--chdir", "/work",
                  "--ro-bind", "/usr/bin", "/usr/bin", "--ro-bind", "/usr/lib", "/usr/lib",
                  "--ro-bind", "/usr/lib64", "/usr/lib64", "--symlink", "usr/bin", "/bin",
                  "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
                  "--ro-bind", args.td_root, "/opt/td", "--ro-bind", args.license_dir, "/opt/td/license"]
        for f in files:
            mounts.extend(["--ro-bind",root/f,"/work/"+f])
        data = dict(case=name, steps=[])
        status = execute(root, data, "td", mounts, ["/opt/td/bin/td.sh", "-b", "flow.tcl"],
                         monotonic_ns()+120_000_000_000)
        save_report(root / "sample.json", json.dumps(data, indent=2)+"\n")
        print(name, "TD exit", status, flush=True)
        if status:
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
