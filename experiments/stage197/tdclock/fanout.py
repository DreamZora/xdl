"""Produce distant tap pairs using one unmodified compiled clock network."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ...evidence_output import save_report
from ...stage133bind.sandbox import libs
from ..td.reports import require
from ..tdpins.compare import run
from .lanes import LOCAL, REMOTE, pairs
from .mesh import HERE, inspector

REVISION = "11df2ab2020eb18fb14223bb168cf8bdc366fe177127c91b9688bf4e139100df"


def calibrated(args, common):
    local = {key: (tile, z, args.primary if key == "pair" else args.rest)
             for key, (tile, z) in pairs().items() if z == "12"}
    local.update({key: (key, a[-1]+b[-1], args.local) for key, (a, b) in LOCAL.items()})
    save_report(args.out/"pairs.json", json.dumps({t: z for t, z, _ in local.values()})+"\n")
    command = [*common, "--ro-bind", args.out/"pairs.json", "/pairs.json"]
    for key, (tile, _, folder) in local.items():
        for mask in range(4):
            for file in ("check.pnl", "design.bit"):
                raw = (folder/f"{key}-{mask}"/"td"/file).resolve(strict=True)
                command.extend(["--ro-bind", raw, f"/samples/{tile}/{mask}/{file}"])
    return command


def prepare(args, command):
    model = args.out/"model"
    model.mkdir()
    result = run([*command, "--bind", model, "/model", "--ro-bind", HERE.parent/"tddata/window.toml",
                  "/window.toml", "/usr/bin/python3", "-SB", "/fanout.py", "prepare"], args.out/"prepare.log")
    require(result.returncode == 0, "shared declarations")
    save_report(args.out/"model.json", result.stdout)


def produce(args):
    exe = (args.kit/"xumi").resolve(strict=True)
    program = ["--ro-bind", exe, "/xumi", *libs([exe]), "--chdir", "/work"]
    target = args.out/"part"
    target.mkdir()
    compiled = run(["--bind", target, "/work", *program, "--ro-bind", args.out/"model", "/data",
                    "/xumi", "device", "compile", "/data", "--out", "pack"], args.out/"compile.log")
    require(compiled.returncode == 0, "device compilation")
    for case, sites in REMOTE.items():
        pads = {"clk": "34"}
        labels = [sites[0][:-2]+"m", sites[1][:-2]+"l"]
        for i, label in enumerate(labels):
            pads[f"d[{i}]"] = label+"_d"
            pads[f"q[{i}]"] = label+"_q"
        for mask in range(5):
            work = args.out/"native"/case/str(mask)
            work.mkdir(parents=True)
            blocked = [label + ("0" if mask & (1 << i) else "3") for i, label in enumerate(labels)]
            board = dict(part="observed_mesh", package="clock_boundary", disabled_switches=blocked, pins=pads)
            save_report(work/"pins.json", json.dumps(board)+"\n")
            result = run(["--bind", work, "/work", *program, "--ro-bind", target/"pack", "/device",
                          "--ro-bind", HERE/"mesh.xum", "/mesh.xum",
                          "/xumi", "implement", "/mesh.xum", "--device-data", "/device", "--pins", "pins.json",
                          "--seed", "1", "--out", "delivery"], work/"implement.log")
            require(result.returncode == 0, f"delivery {case} {mask}")
            report = json.loads(result.stdout)
            require(report["disabled_switches"] == sorted(blocked), "changed constraints")
    save_report(args.out/"revision.txt", REVISION+"\n")


def compare(args, command):
    reference, actual = args.compare
    require((actual/"revision.txt").read_text().strip() == REVISION, "production identity")
    save_report(args.out/"remote.json", json.dumps(REMOTE)+"\n")
    result = run([*command, "--ro-bind", args.out/"remote.json", "/remote.json",
                  "--ro-bind", reference.resolve(strict=True), "/remote",
                  "--ro-bind", (actual/"native").resolve(strict=True), "/native",
                  "/usr/bin/python3", "-SB", "/fanout.py", "audit"], args.out/"audit.log")
    if result.stdout:
        save_report(args.out/"report.json", result.stdout)
    require(result.returncode == 0, "remote comparison failed")


def main():
    cli = ArgumentParser(description=__doc__)
    for key in ("out", "primary", "rest", "local", "kit"):
        cli.add_argument("--"+key, type=Path, required=True)
    cli.add_argument("--compare", nargs=2, type=Path, metavar=("REFERENCE", "NATIVE"))
    args = cli.parse_args()
    require((args.kit/"revision.txt").read_text().strip() == REVISION, "wrong Actions kit")
    os.umask(0o077)
    args.out = args.out.resolve()
    args.out.mkdir()
    common = [*inspector(), "--ro-bind", HERE/"fanout_check.py", "/fanout.py"]
    inputs = calibrated(args, common)
    if args.compare:
        return compare(args, inputs)
    prepare(args, inputs)
    produce(args)


if __name__ == "__main__":
    main()
