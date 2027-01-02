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
BRIDGE_REVISION = "0869eb992fad9058527177e658b1eac0dd8c2dc046570b4d77310143750e3c96"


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
    jobs = [(k, k, "2402") for k in sorted(TRAIN + list(HELD))]
    jobs.extend(("edit-"+k, k, "35171") for k in HELD)
    jobs.extend([("cut", "2345", "2402"), ("restore", "2345", "2402")])
    produce(args.kit, src, native, jobs, lambda name: model / ("cut" if name == "cut" else "full"))
    return native


def produce(kit, src, native, jobs, data):
    exe = (kit / "xumi").resolve(strict=True)
    producer = ["--ro-bind", exe, "/xumi", *libs([exe]),
                "--ro-bind", src / "tddata/truth_probe.xum", "/probe.xum"]
    for name, order, table in jobs:
        folder = native / name
        folder.mkdir()
        pins = dict(zip("abcdy", (*order, "10"), strict=True))
        binding = dict(part="observed_table", package="local_window", pins=pins)
        save_report(folder / "pins.json", json.dumps(binding)+"\n")
        package = data(name)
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


def bridge(args, src, reader):
    out = args.out.resolve()
    data, native = out / "data", out / "runs"
    data.mkdir()
    native.mkdir()
    common = [*reader, "--ro-bind", src/"tdroutes/bridge.py", "/bridge.py"]
    script = ["/usr/bin/python3", "-SB", "/bridge.py"]
    setup = run([*common, "--ro-bind", src/"tddata/window.toml", "/window.toml",
                 "--bind", data, "/out", *script], out/"prepare.log")
    if setup.returncode:
        raise ValueError("bridge preparation failed")
    jobs, targets = [], {}
    for site in json.loads(setup.stdout):
        for case in ("base", "edit", "busy", "write", "wrong", "restore"):
            name = site+"-"+case
            targets[name] = data/site/(case if case in ("busy", "write", "wrong") else "normal")
            jobs.append((name, "2345", str(0xf69d if case == "edit" else 0x0962)))
    produce(args.bridge_kit, src, native, jobs, targets.__getitem__)
    result = run([*common, "--ro-bind", native, "/runs", *script], out/"audit.log")
    if result.returncode:
        raise ValueError("native bridge audit failed")
    save_report(out/"report.json", result.stdout)


def branches(args, reader, src):
    out = args.out.resolve()
    reader.extend(["--ro-bind", src/"tdroutes/branches.py", "/branches.py",
                   "--ro-bind", args.held.resolve(), "/held"])
    if args.reencoded:
        reader.extend(["--ro-bind", args.reencoded.resolve(), "/reencoded",
                       "--ro-bind", args.branches.resolve()/"inputs", "/prepared",
                       "--ro-bind", args.branches.resolve()/"runs", "/native",
                       "--ro-bind", args.prior.resolve()/"runs/2345/delivery", "/original"])
    else:
        inputs = out / "inputs"
        inputs.mkdir()
        reader.extend(["--bind", inputs, "/out", "--ro-bind",
                       args.prior.resolve()/"compiled/full/device.toml", "/device.toml"])
    audit = run([*reader, "/usr/bin/python3", "-SB", "/branches.py"], out / "audit.log")
    if audit.returncode:
        raise ValueError("branch audit failed")
    save_report(out / "report.json", audit.stdout)
    if not args.reencoded:
        rows = json.loads(audit.stdout)["cases"]
        jobs = [(label, values["pads"], "2402") for label, values in rows.items()]
        jobs.extend((name, rows["c00"]["pads"], "2402") for name in ("cut", "restore"))
        (out/"runs").mkdir()
        produce(args.kit, src, out/"runs", jobs, lambda name: inputs/name)


def inputs(cli):
    for field in ("train", "first", "second", "graph", "planes", "package", "out"):
        cli.add_argument("--"+field, type=Path, required=True)


def main():
    cli = ArgumentParser(description=__doc__)
    inputs(cli)
    cli.add_argument("--held", type=Path)
    cli.add_argument("--edit", type=Path)
    cli.add_argument("--kit", type=Path)
    cli.add_argument("--prior", type=Path)
    cli.add_argument("--reencoded", type=Path)
    cli.add_argument("--prepare-branches", action="store_true")
    cli.add_argument("--branches", type=Path)
    cli.add_argument("--relocate", nargs=4, type=Path, metavar=("ADJACENT", "FAR", "BOUNDARY", "MOVES"))
    cli.add_argument("--feedthroughs", type=Path)
    cli.add_argument("--bridge-kit", type=Path)
    args = cli.parse_args()
    if args.feedthroughs and not args.relocate:
        cli.error("supply --relocate with --feedthroughs")
    if args.bridge_kit and (not args.feedthroughs or
                            (args.bridge_kit / "revision.txt").read_text().strip() != BRIDGE_REVISION):
        cli.error("supply --feedthroughs and the pinned kit for bridge replay")
    if bool(args.held) != bool(args.edit):
        cli.error("supply both --held and --edit or neither")
    if args.kit and (not args.held or (args.kit / "revision.txt").read_text().strip() != REVISION):
        cli.error("native replay needs held, edit and the pinned kit")
    if args.prepare_branches and (not args.prior or not args.kit or args.reencoded or args.branches):
        cli.error("branch preparation needs --prior, --kit and no regenerated data")
    if args.branches and not args.reencoded:
        cli.error("supply --reencoded with --branches")
    if args.prior and ((args.kit and not args.prepare_branches) or not args.held):
        cli.error("use --prior instead of --kit with --held and --edit")
    if args.reencoded and not args.prior:
        cli.error("provide --prior for same-route comparison")
    os.umask(0o077)
    args.out.mkdir()
    src = Path(__file__).resolve().parent.parent
    reader = calibration(args, src)
    return exercise(args, reader, src)


def calibration(args, src):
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
    return reader


def exercise(args, reader, src):
    if args.relocate:
        if args.kit or args.prior or args.held:
            cli.error("--relocate reads only the calibration and the four relocation groups")
        for folder, path in zip(("adjacent", "far", "boundary", "moves"), args.relocate, strict=True):
            reader.extend(["--ro-bind", path.resolve(), "/"+folder])
        reader.extend(["--ro-bind", src/"tdroutes/transfer.py", "/transfer.py",
                       "--ro-bind", src/"tddata/sites.py", "/sites.py"])
        script = "/transfer.py"
        if args.feedthroughs:
            from ..tddata.__main__ import LABELS
            save_report(args.out / "tables.json", json.dumps(LABELS)+"\n")
            script = "/feedthrough.py"
            reader.extend(["--ro-bind", args.relocate[0].resolve(), "/training",
                           "--ro-bind", args.out.resolve()/"tables.json", "/tables.json",
                           "--ro-bind", args.feedthroughs.resolve(), "/fields.json",
                           "--ro-bind", src/"tdroutes/feedthrough.py", script,
                           "--ro-bind", src/"tddata/predict.py", "/predict.py",
                           "--ro-bind", src/"tddata/workloads.py", "/workloads.py"])
        if args.bridge_kit:
            return bridge(args, src, reader)
        result = run([*reader, "/usr/bin/python3", "-SB", script], args.out / "audit.log")
        if result.returncode:
            raise ValueError("relocation audit failed")
        save_report(args.out / "report.json", result.stdout)
        return
    if args.prepare_branches or args.branches:
        return branches(args, reader, src)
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
