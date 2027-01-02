"""Run the EG4 route audit offline without exposing the license or installation."""
from argparse import ArgumentParser
import os
from pathlib import Path

from ...evidence_output import save_report
from ..tdpins.compare import run


def main():
    cli = ArgumentParser(description=__doc__)
    for field in ("train", "first", "second", "graph", "planes", "package", "out"):
        cli.add_argument("--"+field, type=Path, required=True)
    cli.add_argument("--held", type=Path)
    cli.add_argument("--edit", type=Path)
    args = cli.parse_args()
    if bool(args.held) != bool(args.edit):
        cli.error("supply both --held and --edit or neither")
    os.umask(0o077)
    args.out.mkdir()
    src = Path(__file__).resolve().parent.parent
    reader = ["--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
              "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
              "--ro-bind", src / "tdroutes/audit.py", "/audit.py",
              "--ro-bind", src / "tdpins/readback.py", "/pins.py",
              "--ro-bind", src / "tddata/check.py", "/check.py",
              "--ro-bind", src / "tddata/compare.py", "/projection.py",
              "--ro-bind", src / "tdtruth/readback.py", "/readback.py",
              "--ro-bind", src / "tdtruth/readback.py", "/controls.py",
              "--ro-bind", src / "tdgraph/readback.py", "/graph.py",
              "--ro-bind", src / "td/frames.py", "/frames.py",
              "--ro-bind", args.package.resolve() / "td.log", "/package/td.log",
              "--ro-bind", args.graph.resolve(), "/full.dmp",
              "--ro-bind", args.train.resolve(), "/train", "--chdir", "/tmp"]
    for name in ("first", *(f"plane{i}" for i in range(5))):
        reader.extend(["--ro-bind", (args.planes/name).resolve(), "/planes/"+name])
    for name in ("first", "ab", "cd", "both"):
        source = args.second if name == "both" else args.first
        reader.extend(["--ro-bind", (source/name).resolve(), "/controls/"+name])
    if args.held:
        reader.extend(["--ro-bind", args.held.resolve(), "/held",
                       "--ro-bind", args.edit.resolve(), "/edit"])
    audit = run([*reader, "/usr/bin/python3", "-SB", "/audit.py"], args.out / "audit.log")
    if audit.returncode:
        raise ValueError("private audit failed")
    save_report(args.out / "report.json", audit.stdout)


if __name__ == "__main__":
    main()
