"""Isolated full 32-row compare of L.FUNC5, with F/G selection from independent RTL."""
from argparse import ArgumentParser
from pathlib import Path
import json
import os
import re
import sys

if __package__:
    from ...stage133bind.sandbox import libs
    from ...evidence_output import save_report
    from ..tdpins.compare import run
    from ..tddata.compare import REVISION
    from .fixtures import PAIRS, FIVE
else:
    from fixtures import PAIRS, FIVE
    from frames import check


def prepare():
    fields = json.loads(Path("/fields.json").read_text())
    offset = json.loads(Path("/shift.json").read_text())["x3y54"]
    source = Path("/template").read_text().replace("isolated-halves-r1", "func5-r1")
    source = (source.replace('"d", "y"', '"d", "e", "y"')
              .replace('"xd", "z"', '"xd", "xe", "z"')
              .replace('"ic", "id"', '"ic", "id", "ie"')
              .replace('"ic","id"', '"ic","id","ie"')
              .replace('id="xd", q=', 'id="xd", ie="xe", q='))
    source += "\n" + Path("/fifth.toml").read_text()
    for z, lane in PAIRS:
        low = fields[f"z{z}_F{lane}"]
        high = fields[f"z{z}_G{lane}"]
        addresses = [a+offset for a in low+high]
        check(len(set(addresses)) == 32, "overlapping halves")
        dest = Path("/model")/f"z{z}_{lane}"
        dest.mkdir()
        with (dest/"device.toml").open("x") as f:
            f.write(source.replace('"@rows"', json.dumps(addresses)))


def main():
    cli = ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="action", required=True)
    for name, fields in (("project", ("kit",)), ("verify", ("logic", "func", "native", "down", "origin"))):
        action = sub.add_parser(name)
        for k in ("out", "prepared", *fields):
            action.add_argument("--"+k, type=Path, required=True)
    args = cli.parse_args()
    os.umask(0o077)
    out = args.out.resolve()
    out.mkdir()
    source = args.prepared.resolve()
    here = Path(__file__).resolve().parent
    reader = ["--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
              "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
              "--ro-bind", here/"func5_check.py", "/func5_check.py",
              "--ro-bind", here/"reader.py", "/reader.py", "--ro-bind", here/"fixtures.py", "/fixtures.py",
              "--ro-bind", here/"five.py", "/five.py", "--ro-bind", here.parent/"tddata/check.py", "/check.py",
              "--ro-bind", here.parent/"tddata/compare.py", "/projection.py",
              "--ro-bind", here.parent/"tdtruth/readback.py", "/readback.py",
              "--ro-bind", here.parent/"td/frames.py", "/frames.py",
              "--ro-bind", source/"fields.json", "/fields.json",
              "--ro-bind", source/"model/shift.json", "/shift.json", "--chdir", "/tmp"]
    if args.action == "verify":
        for name in ("logic", "func", "native", "down", "origin"):
            reader.extend(["--ro-bind", getattr(args, name).resolve(), "/"+name])
        proc = run([*reader, "/usr/bin/python3", "-SB", "/five.py", "verify"], out/"verify.log")
        save_report(out/"report.json", proc.stdout)
        return proc.returncode
    if (args.kit/"revision.txt").read_text().strip() != REVISION:
        cli.error("expected " + REVISION)
    model = out/"model"
    model.mkdir()
    proc = run([*reader, "--bind", model, "/model", "--ro-bind", here/"fifth.toml", "/fifth.toml",
                "--ro-bind", source/"template", "/template",
                "/usr/bin/python3", "-SB", "/five.py", "project"], out/"prepare.log")
    if proc.returncode:
        return proc.returncode
    exe = (args.kit/"xumi").resolve(strict=True)
    producer = ["--ro-bind", exe, "/xumi", *libs([exe]), "--ro-bind", here/"truth5.xum", "/truth5.xum",
                "--ro-bind", here/"pins5.json", "/pins.json"]
    for z, lane in PAIRS:
        key = f"z{z}_{lane}"
        for case, mask in FIVE.items():
            work = out/"native"/key/case
            work.mkdir(parents=True)
            proc = run([*producer, "--ro-bind", model/key, "/data", "--bind", work, "/work",
                        "--chdir", "/work", "/xumi", "implement", "/truth5.xum", "-P", f"T={int(mask,16)}",
                        "--device-data", "/data", "--pins", "/pins.json", "--seed", "1", "--out", "delivery"],
                       work/"stderr.log")
            if proc.returncode or json.loads(proc.stdout)["implementation"] != "native":
                raise ValueError(f"failed projection: {key} {case}")
    return 0


if __name__ == "__main__":
    if __package__:
        raise SystemExit(main())
    if sys.argv[1] == "project":
        prepare()
    elif sys.argv[1] == "verify":
        from func5_check import verify
        print(json.dumps(verify(), indent=2))
