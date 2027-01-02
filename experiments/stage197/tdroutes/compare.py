"""Run the EG4 route audit offline without exposing the license or installation."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ...evidence_output import save_report
from ...stage133bind.sandbox import libs
from .__main__ import HELD, TRAIN
from ..tdpins.compare import run


REVISION = "62cb52613fc84d1c982c0ba747d90a870b5a98f597ff70dfa7a21a2a6c551c56"


def implementations(args, reader, src):
    out = args.out.resolve()
    model, native = out / "compiled", out / "runs"
    model.mkdir()
    native.mkdir()
    setup = run([*reader, "--bind", model, "/model", "--ro-bind", src / "tddata/window.toml",
                 "/window.toml", "/usr/bin/python3", "-SB", "/audit.py"], out / "prepare.log")
    if setup.returncode:
        raise ValueError("private data preparation failed")
    save_report(out / "calibration.json", setup.stdout)
    exe = (args.kit / "xumi").resolve(strict=True)
    producer = ["--ro-bind", exe, "/xumi", *libs([exe]),
                "--ro-bind", src / "tddata/truth_probe.xum", "/probe.xum"]
    jobs = [(k, k, "2402") for k in sorted(TRAIN + list(HELD))]
    jobs.extend(("edit-"+k, k, "35171") for k in HELD)
    jobs.extend([("cut", "2345", "2402"), ("restore", "2345", "2402")])
    for name, order, table in jobs:
        folder = native / name
        folder.mkdir()
        pins = dict(zip("abcdy", (*order, "10"), strict=True))
        binding = dict(part="observed_table", package="local_window", pins=pins)
        save_report(folder / "pins.json", json.dumps(binding)+"\n")
        package = model / ("cut" if name == "cut" else "full")
        result = run([*producer, "--ro-bind", package, "/data", "--bind", folder, "/work",
                      "--chdir", "/work", "/xumi", "implement", "/probe.xum", "-P", "T="+table,
                      "--device-data", "/data", "--pins", "pins.json", "--seed", "1",
                      "--out", "delivery"], folder / "stderr.log")
        if result.returncode:
            if (result.returncode != 1 or "E_IMPLEMENT" not in result.stderr
                    or (folder / "delivery").exists()):
                raise ValueError("unexpected native failure: "+name)
        elif name == "cut" or json.loads(result.stdout)["implementation"] != "native":
            raise ValueError("invalid delivery: "+name)
    return native


def main():
    cli = ArgumentParser(description=__doc__)
    for field in ("train", "first", "second", "graph", "planes", "package", "out"):
        cli.add_argument("--"+field, type=Path, required=True)
    cli.add_argument("--held", type=Path)
    cli.add_argument("--edit", type=Path)
    cli.add_argument("--kit", type=Path)
    cli.add_argument("--prior", type=Path)
    cli.add_argument("--reencoded", type=Path)
    args = cli.parse_args()
    if bool(args.held) != bool(args.edit):
        cli.error("supply both --held and --edit or neither")
    if args.kit and (not args.held or (args.kit / "revision.txt").read_text().strip() != REVISION):
        cli.error("native replay needs held, edit and the pinned kit")
    if args.prior and (args.kit or not args.held):
        cli.error("use --prior instead of --kit with --held and --edit")
    if args.reencoded and not args.prior:
        cli.error("provide --prior for same-route comparison")
    os.umask(0o077)
    args.out.mkdir()
    src = Path(__file__).resolve().parent.parent
    reader = ["--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
              "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
              "--ro-bind", src / "tdroutes/audit.py", "/audit.py",
              "--ro-bind", src / "tdroutes/native.py", "/native.py",
              "--ro-bind", src / "tdroutes/same.py", "/same.py",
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
    if args.kit:
        directory = implementations(args, reader, src)
        reader.extend(["--ro-bind", directory, "/native"])
    if args.prior:
        reader.extend(["--ro-bind", args.prior.resolve() / "runs", "/native"])
        if args.reencoded:
            reader.extend(["--ro-bind", args.reencoded.resolve(), "/reencoded"])
        else:
            destination = args.out.resolve() / "sources"
            destination.mkdir()
            reader.extend(["--bind", destination, "/export"])
    if args.held:
        reader.extend(["--ro-bind", args.held.resolve(), "/held",
                       "--ro-bind", args.edit.resolve(), "/edit"])
    audit = run([*reader, "/usr/bin/python3", "-SB", "/audit.py"], args.out / "audit.log")
    if audit.returncode:
        raise ValueError("private audit failed")
    save_report(args.out / "report.json", audit.stdout)


if __name__ == "__main__":
    main()
