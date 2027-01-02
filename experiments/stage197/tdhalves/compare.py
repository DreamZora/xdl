"""Freeze all site projections before the independent validation group is run."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path
import re

from ...evidence_output import save_report
from ...stage133bind.sandbox import libs
from ..tdpins.compare import run
from ..tddata.compare import REVISION
from .fixtures import FIELDS, SAMPLES, TEST, role


def main():
    cli = ArgumentParser(description=__doc__)
    actions = cli.add_subparsers(dest="action", required=True)
    for command, fields in [("train", ("kit", "first", "labels", "planes", "package", "predictions", "m1")),
                            ("verify", ("prepared", "test"))]:
        action = actions.add_parser(command)
        for name in ("out", *fields):
            action.add_argument("--"+name, type=Path, required=True)
    args = cli.parse_args()
    if args.action == "train" and (args.kit/"revision.txt").read_text().strip() != REVISION:
        cli.error("expected " + REVISION)
    os.umask(0o077)
    out = args.out.resolve()
    here = Path(__file__).resolve().parent
    data = here.parent/"tddata"
    out.mkdir()
    reader = ["--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
              "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
              "--ro-bind", here/"reader.py", "/reader.py", "--ro-bind", here/"fixtures.py", "/fixtures.py",
              "--ro-bind", data/"check.py", "/check.py", "--ro-bind", data/"compare.py", "/projection.py",
              "--ro-bind", here.parent/"tdtruth/readback.py", "/readback.py",
              "--ro-bind", here.parent/"td/frames.py", "/frames.py", "--chdir", "/tmp"]
    if args.action == "verify":
        prepared = args.prepared.resolve()
        proc = run([*reader, "--ro-bind", args.test.resolve(), "/test",
                    "--ro-bind", prepared/"fields.json", "/fields.json",
                    "--ro-bind", prepared/"model/shift.json", "/shift.json",
                    "--ro-bind", prepared/"native", "/native",
                    "/usr/bin/python3", "-SB", "/reader.py", "verify"], out/"verify.log")
        save_report(out/"report.json", proc.stdout)
        return proc.returncode

    native = out/"native"
    model = out/"model"
    model.mkdir()
    # The displacement model does not assert any timing coverage.
    source = (data/"window.toml").read_text()
    source = re.sub(r"^arcs = \[.*?\]\n(?=\n)", "", source, flags=re.S | re.M)
    source = re.sub(r"^(?:timing_source|delay_ps) = .*?\n", "", source, flags=re.M)
    source = source.replace('"timing", ', '').replace("sdf-local-r1", "isolated-halves-r1")
    save_report(out/"template", source)
    calibration = [*reader, "--ro-bind", out/"template", "/template", "--bind", model, "/model",
                   "--ro-bind", args.package.resolve()/"td.log", "/package/td.log",
                   "--ro-bind", args.predictions.resolve()/"prediction.json", "/m.json",
                   "--ro-bind", args.m1.resolve(), "/m1",
                   "--ro-bind", args.first.resolve(), "/first", "--ro-bind", args.labels.resolve(), "/labels"]
    for name in ("first", *(f"plane{i}" for i in range(5))):
        calibration.extend(["--ro-bind", (args.planes/name).resolve(), "/planes/"+name])
    proc = run([*calibration, "/usr/bin/python3", "-SB", "/reader.py", "train"], out/"train.log")
    if proc.returncode:
        return proc.returncode
    save_report(out/"fields.json", proc.stdout)

    exe = (args.kit/"xumi").resolve(strict=True)
    producer = ["--ro-bind", exe, "/xumi", *libs([exe]),
                "--ro-bind", data/"truth_probe.xum", "/truth_probe.xum",
                "--ro-bind", data/"pins.json", "/pins.json"]
    for tile in TEST:
        for field in FIELDS:
            site = role(*field)
            for name, mask in SAMPLES.items():
                work = native/tile/site/name
                work.mkdir(parents=True)
                proc = run([*producer, "--ro-bind", model/tile/site, "/data", "--bind", work, "/work",
                            "--chdir", "/work", "/xumi", "implement", "/truth_probe.xum",
                            "-P", f"T={int(mask,16)}", "--device-data", "/data", "--pins", "/pins.json",
                            "--seed", "1", "--out", "delivery"], work/"stderr.log")
                if proc.returncode or json.loads(proc.stdout)["implementation"] != "native":
                    raise ValueError(f"failed to project {tile} {site} {name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
