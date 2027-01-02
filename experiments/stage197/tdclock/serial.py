"""Compare the archived-transport inspector to the wiring-only prediction."""
import json
from ...stage133bind.sandbox import libs
from ..td.reports import require
from ..tdpins.compare import run
from ..tddata.boards import SERIAL


def native_controls(args, out, cases):
    revision = (args.kit/"revision.txt").read_text().strip()
    require(revision=="62cb52613fc84d1c982c0ba747d90a870b5a98f597ff70dfa7a21a2a6c551c56", "revision")
    exe = (args.kit/"xumi").resolve(strict=True)
    tool = ["--ro-bind",exe,"/xumi",*libs([exe]),"--chdir","/tmp"]
    stats = dict(revision=revision, cases={}, mismatches=0, checked=0)
    for name in SERIAL:
        i = cases.index(name)
        points = json.loads((out/f"{i}.json").read_text())
        options = [arg for bit,_ in points for arg in ("--bit",str(bit))]
        image = (args.serial/name/"td/design.bit").resolve(strict=True)
        result = run([*tool,"--ro-bind",out/f"{i}.toml","/device/device.toml",
                      "--ro-bind",image,"/control.bit", "/xumi", "device","inspect",
                      "/device","--image","/control.bit", *options], out/f"native-{i}.log")
        require(result.returncode == 0, "native inspection failed")
        report = json.loads(result.stdout)
        require(report["image"]["packets"] == 1280, "packet count")
        wrong = 0
        for (bit,value), item in zip(points, report["matches"], strict=True):
            require(item["bit"]==bit and item["sent"] and type(item["value"]) is bool, "bit coverage")
            wrong += int(item["value"] != value)
        stats["cases"][name] = dict(checked=len(points), mismatches=wrong)
        stats["mismatches"] += wrong
        stats["checked"] += len(points)
    return stats
