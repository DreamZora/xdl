"""Separate local calibration, Xumi production and TD clock comparison."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ...evidence_output import save_report
from ...stage133bind.sandbox import libs
from ..td.reports import require
from ..tdpins.compare import run
from .lanes import pairs

HERE = Path(__file__).resolve().parent
TILES = tuple(tile for tile, pair in pairs().values() if pair == "12")


def inspector():
    command = ["--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
               "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
               "--chdir", "/tmp"]
    for name, module in dict(frames="td/frames", readback="tdtruth/readback", trees="tdroutes/trees",
                             pins="tdpins/readback", projection="tddata/compare", check="tddata/check",
                             graph="tdgraph/readback", controls="tdtruth/readback",
                             mesh="tdclock/mesh_check").items():
        command.extend(["--ro-bind", HERE.parent/(module+".py"), "/"+name+".py"])
    return command


def reader(args, phase, native=None):
    command = inspector()
    training = phase == "prepare"
    for key, (tile, pair) in pairs().items():
        if pair != ("12" if training else "03"):
            continue
        directory = args.primary if key == "pair" else args.rest
        for mask in range(4 if training else 5):
            folder = directory/f"{key}-{mask}"/"td"
            for file in ("design.bit", "check.pnl"):
                command.extend(["--ro-bind", (folder/file).resolve(strict=True), f"/samples/{tile}/{mask}/{file}"])
    if training:
        command.extend(["--bind", args.out/"model", "/model",
                        "--ro-bind", HERE.parent/"tddata/window.toml", "/window.toml"])
    else:
        command.extend(["--ro-bind", native, "/native"])
    result = run([*command, "/usr/bin/python3", "-SB", "/mesh.py", phase], args.out/(phase+".log"))
    require(result.returncode == 0, phase)
    return json.loads(result.stdout)


def produce(out, exe):
    for tile in TILES:
        package = out/"model"/tile
        for mask in (0, 1, 2, 3, 4):
            work = out/"native"/tile/str(mask)
            work.mkdir(parents=True)
            blocked = [half + ("0" if mask & (1 << i) else "3") for i, half in enumerate("ml")]
            board = dict(part="observed_mesh", package="clock_boundary", disabled_switches=blocked,
                         pins={"clk": "34", "d[0]": "2", "d[1]": "3", "q[0]": "10", "q[1]": "11"})
            save_report(work/"pins.json", json.dumps(board)+"\n")
            result = run(["--ro-bind", exe, "/xumi", *libs([exe]),
                          "--ro-bind", HERE/"mesh.xum", "/mesh.xum",
                          "--ro-bind", package, "/device",
                          "--bind", work, "/work", "--chdir", "/work",
                          "/xumi", "implement", "/mesh.xum", "--device-data", "/device",
                          "--pins", "pins.json", "--seed", "1", "--out", "delivery"], work/"implement.log")
            require(result.returncode == 0, f"delivery failed for {tile} {mask}")
            report = json.loads(result.stdout)
            require(report["disabled_switches"] == sorted(blocked), "unexpected exclusions")


def main():
    cli = ArgumentParser(description=__doc__)
    for option in ("out", "primary", "rest", "kit"):
        cli.add_argument("--"+option, type=Path, required=True)
    cli.add_argument("--revision", required=True)
    cli.add_argument("--recheck", type=Path, help="reuse a complete delivery set from this kit")
    args = cli.parse_args()
    if (args.kit/"revision.txt").read_text().strip() != args.revision:
        cli.error("wrong Actions revision")
    os.umask(0o077)
    args.out = args.out.resolve()
    args.out.mkdir()
    if args.recheck:
        native = (args.recheck/"native").resolve(strict=True)
        require((args.recheck/"revision.txt").read_text().strip() == args.revision, "production revision")
    else:
        (args.out/"model").mkdir()
        reader(args, "prepare")
        produce(args.out, (args.kit/"xumi").resolve(strict=True))
        save_report(args.out/"revision.txt", args.revision+"\n")
        native = args.out/"native"
    result = reader(args, "audit", native)
    require(set(result) == set(TILES), "missing observation")
    report = dict(revision=args.revision, tiles=result, design="mesh.xum", calibrated=12,
                  generated=15, frames_per_image=1259, fields_per_image=20,
                  timing="not_verified", board="not_run", full_bitstream="not_run")
    save_report(args.out/"report.json", json.dumps(report, indent=2)+"\n")


if __name__ == "__main__":
    main()
