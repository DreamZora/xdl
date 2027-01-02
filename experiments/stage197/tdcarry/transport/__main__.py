"""Run transport comparisons only in the authorized offline environment."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ....evidence_output import save_report
from ....stage133bind.sandbox import libs
from ...td.frames import CASES as ARCHIVE
from ...td.reports import require
from ...tdpads.selection import ALL as PAD_CASES
from ...tdclock.mesh import inspector
from ...tdpins.compare import run
from ..joint import CASES, REVISION, mount
from .options import VERSIONS

HERE = Path(__file__).resolve().parent


def produce(args):
    require((args.kit/"revision.txt").read_text().strip() == REVISION, "Actions revision")
    save_report(args.out/"revision.txt", REVISION+"\n")
    out = args.out/"device"
    out.mkdir()
    cmd = inspector()
    if args.version_series:
        tags = {f"v{k:02x}": (bytes([k])+b"UMI").hex() for k in VERSIONS}
        samples = dict.fromkeys(tags, CASES["base"])
    else:
        tags = {"base": b"XUMI".hex(), "alternate": b"XUMJ".hex()}
        samples = CASES | {"alternate": CASES["base"]}
    save_report(args.out/"tags.json", json.dumps(tags)+"\n")
    mount(cmd, args.out/"tags.json", "tags.json")
    mount(cmd, args.model/"device.toml", "device.toml")
    for name in ("recipe.toml", "prepare.py"):
        mount(cmd, HERE/name, name)
    task = run([*cmd, "--bind", out, "/out", "/usr/bin/python3", "-SB", "/prepare.py"],
               args.out/"prepare.log")
    require(task.returncode == 0, "prepare")
    exe = (args.kit/"xumi").resolve(strict=True)
    tool = ["--ro-bind", exe, "/xumi", *libs([exe]), "--chdir", "/work"]
    for label in tags:
        work = args.out/("pack-"+label)
        work.mkdir()
        task = run(["--bind", work, "/work", *tool, "--ro-bind", out/(label+".toml"), "/part/device.toml",
                    "/xumi", "device", "compile", "/part", "--out", "pack"], work/"compile.log")
        require(task.returncode == 0, "compile "+label)
    for name, (key, init, clock, _) in samples.items():
        label = name if name in tags else "base"
        pack = args.out/("pack-"+label)/"pack"
        work = args.out/name
        work.mkdir()
        task = run(["--bind", work, "/work", *tool, "--ro-bind", pack, "/part",
                    "--ro-bind", HERE.parent/"divider.xum", "/divider.xum",
                    "--ro-bind", (args.model/(clock+".json")).resolve(strict=True), "/pins.json",
                    "/xumi", "implement", "/divider.xum", "-P", f"KEY={key}", "-P", f"INIT={init}",
                    "--device-data", "/part", "--pins", "/pins.json", "--seed", "1", "--out", "delivery"],
                   work/"implement.log")
        require(task.returncode == 0 and json.loads(task.stdout)["implementation"] == "native", "implement "+name)


def audit(args):
    for root in (args.production, args.previous):
        require((root/"revision.txt").read_text().strip() == REVISION, "producer revision")
    cmd = inspector()
    save_report(args.out/"cases.json", json.dumps(CASES)+"\n")
    mount(cmd, args.out/"cases.json", "cases.json")
    mount(cmd, HERE/"audit.py", "audit.py")
    mount(cmd, args.production/"revision.txt", "revision.txt")
    for name in (*CASES, "alternate"):
        for member in ("image.bit", "layout.json", "circuit.json", "report.json"):
            mount(cmd, args.production/name/"delivery"/member, "runs/"+name+"/"+member)
            if name != "alternate":
                mount(cmd, args.previous/"expanded"/name/"delivery"/member, "prior/"+name+"/"+member)
        if name != "alternate":
            mount(cmd, args.vendor/name/"td/design.bit", "td/"+name)
    for design, strategy, seed in ARCHIVE:
        source = args.history/design/f"{strategy}-{seed}"
        mount(cmd, source/"td/design.bit", f"old/{design}/{strategy}-{seed}.bit")
        mount(cmd, source/"inputs/flow.tcl", f"old/{design}/{strategy}-{seed}.tcl")
        mount(cmd, source/"td.log", f"old/{design}/{strategy}-{seed}.log")
    for name in PAD_CASES:
        mount(cmd, args.pads/name/"td/design.bit", "pads/"+name)
    damage = args.out/"damage"
    damage.mkdir()
    task = run([*cmd, "--bind", damage, "/damage", "/usr/bin/python3", "-SB", "/audit.py"], args.out/"audit.log")
    save_report(args.out/"report.json", task.stdout)
    require(task.returncode == 0, "audit")


def inspect(args):
    require((args.kit/"revision.txt").read_text().strip() == REVISION and
            (args.production/"revision.txt").read_text().strip() == REVISION, "inspector revision")
    exe = (args.kit/"xumi").resolve(strict=True)
    report = json.loads((args.audit/"report.json").read_bytes())
    observations = {}
    for name in (*CASES, "alternate", *report["faults"], "again"):
        sample = "base" if name == "again" else name
        bad = sample in report["faults"]
        path = args.audit/"damage"/sample if bad else args.production/sample/"delivery/image.bit"
        pack = args.production/("pack-alternate" if sample == "alternate" else "pack-base")/"pack"
        task = run(["--ro-bind", exe, "/xumi", *libs([exe]), "--ro-bind", pack.resolve(strict=True), "/part",
                    "--ro-bind", path.resolve(strict=True), "/fragment", "--chdir", "/tmp",
                    "/xumi", "device", "inspect", "/part", "--image", "/fragment", "--site", "ten"],
                   args.out/(name+".log"))
        if bad:
            require(task.returncode == 1 and "E_DEVICE_INSPECT" in task.stderr and not task.stdout, name)
            observations[name] = "E_DEVICE_INSPECT"
        else:
            require(task.returncode == 0, name)
            data = json.loads(task.stdout)
            values = data["matches"][0]["values"]
            key = CASES.get(sample, CASES["base"])[0]
            require(values == [i == key for i in range(16)] and
                    data["image"]["packets"] == 1273 and not data["image"]["skipped"], "wire readback "+name)
            observations[name] = dict(key=key, packets=data["image"]["packets"], bytes=data["image"]["bytes"])
    require(observations["base"] == observations["again"], "inspection recovery")
    save_report(args.out/"inspect.json", json.dumps(observations, indent=2)+"\n")


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True)
    steps = cli.add_subparsers(required=True)
    for action, names in ((produce, ("kit", "model")), (audit, ("production", "previous", "vendor", "history", "pads")),
                          (inspect, ("kit", "production", "audit"))):
        sub = steps.add_parser(action.__name__)
        if action is produce:
            sub.add_argument("--version-series", action="store_true")
        sub.set_defaults(action=action)
        for name in names:
            sub.add_argument("--"+name, type=Path, required=True)
    args = cli.parse_args()
    os.umask(0o077)
    args.out = args.out.resolve()
    args.out.mkdir()
    args.action(args)


if __name__ == "__main__":
    main()
