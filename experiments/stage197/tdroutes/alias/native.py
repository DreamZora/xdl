"""Use an isolated Actions binary between field preparation and independent readback."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ....evidence_output import save_report
from ....stage133bind.sandbox import libs
from ...td.reports import require
from ...tdpins.compare import run
from ..divider.__main__ import mounts

HERE = Path(__file__).resolve().parent
REVISION = "d1bfd340b15ad125eb5839a5dc7c19a94eb9c9af30af8b0e79e520d569beb5aa"


def produce(args):
    kit = args.archive/"eg4-53278589939"
    require((kit/"revision.txt").read_text().strip() == REVISION, "Actions binary")
    program = kit/"xumi"
    shared = ["--ro-bind", program, "/xumi", *libs([program]), "--chdir", "/work"]
    package = args.prepared.resolve(strict=True)/"data"
    result = run(["--bind", args.out, "/work", *shared,
                  "--ro-bind", package/"device.toml", "/part/device.toml", "/xumi",
                  "device", "compile", "/part", "--out", "compiled"], args.out/"compile.log")
    require(result.returncode == 0, "compile")
    report = dict(revision=REVISION, cases={})
    for case in ("base", "open0", "open1", "open2", "open3", "conflict", "restore"):
        work = args.out/case
        work.mkdir()
        pins = case if case.startswith("open") else "pins"
        part = ((package/"conflict.toml", "/part/device.toml") if case == "conflict" else
                (args.out/"compiled", "/part"))
        trial = run(["--bind", work, "/work", *shared, "--ro-bind", *part,
                     "--ro-bind", HERE/"probes.xum", "/probes.xum",
                     "--ro-bind", package/(pins+".json"), "/pins.json",
                     "/xumi", "implement", "/probes.xum", "--device-data", "/part",
                     "--pins", "/pins.json", "--seed", "1", "--out", "delivery"], work/"run.log")
        if case in ("base", "restore"):
            require(trial.returncode == 0 and json.loads(trial.stdout)["implementation"] == "native", case)
            report["cases"][case] = "delivered"
        else:
            require(trial.returncode == 1 and "E_IMPLEMENT" in trial.stderr and
                    not (work/"delivery").exists(), "must reject "+case)
            report["cases"][case] = "E_IMPLEMENT"
    save_report(args.out/"status.json", json.dumps(report, indent=2)+"\n")


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--archive", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    steps = cli.add_subparsers(required=True, dest="action")
    for name, params in (("prepare", ["witness"]), ("produce", ["prepared"]),
                         ("compare", ["witness", "production", "reload"])):
        parser = steps.add_parser(name)
        for field in params:
            parser.add_argument("--"+field, required=True, type=Path)
    args = cli.parse_args()
    os.umask(0o077)
    args.archive = args.archive.resolve(strict=True)
    args.out = args.out.resolve()
    args.out.mkdir()
    if args.action == "produce":
        return produce(args)
    args.extended = args.archive/"tdcarry/routing-verify-1"
    args.passes = True
    command = mounts(args)
    for name in ("alias", "witness", "window"):
        command.extend(["--ro-bind", HERE/(name+".py"), "/"+name+".py"])
    command.extend(["--ro-bind", (args.witness/"witness.json").resolve(strict=True), "/proof.json"])
    if args.action == "prepare":
        (args.out/"data").mkdir()
        command.extend(["--bind", args.out/"data", "/out"])
    else:
        require(json.loads((args.production/"status.json").read_bytes())["revision"] == REVISION, "revision")
        command.extend(["--ro-bind", args.production.resolve(strict=True), "/runs",
                        "--ro-bind", args.reload.resolve(strict=True), "/reload"])
    result = run([*command, "/usr/bin/python3", "-SB", "/window.py", args.action], args.out/"read.log")
    save_report(args.out/"report.json", result.stdout)
    require(result.returncode == 0, "window "+args.action)


if __name__ == "__main__":
    main()
