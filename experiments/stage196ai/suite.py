"""The fourth-round holdout; the host owns protocol, scheduling and publication."""
import json
from pathlib import Path

from . import devices, profiles
from .native import Native

FROZEN = "43051ffcd529a2b0762adc55377ea27983132b993e6634707b5b2936b585560f"


def tasks():
    return {**devices.tasks(), **profiles.tasks()}


def material(exe, task):
    module = devices if task.name.startswith("D") else profiles
    return module.material(exe, task)


def assess(exe, task, files, index):
    module = devices if task.name.startswith("D") else profiles
    return module.assess(exe, task, files, index)


def examples(exe):
    """Public schema 2 and profile examples, outside the dispatch projects."""
    experiments = Path(__file__).resolve().parent.parent
    with Native(exe) as n:
        def call(*args):
            p = n.run(*args)
            if p.returncode:
                raise ValueError(f"{args}: {p.stderr}")
            return json.loads(p.stdout)

        def copy(src, dst):
            (n.root / dst).write_bytes(src.read_bytes())

        source = experiments / "stage184/description"
        (n.root / "named").mkdir()
        copy(source / "device.toml", "named/device.toml")
        copy(source / "examples/demo.xum", "demo.xum")
        copy(source / "examples/pins.json", "pins.json")
        declaration = call("device", "check", "named")
        call("device", "compile", "named", "--out", "packed")
        lookup = call("device", "inspect", "named", "--site", "cell", "--bit", "1", "--switch", "a")
        site, bit, arc = lookup["matches"]
        if (site["ports"]["I0"]["pin"] != "low" or bit["owners"][0]["parameter"] != 1
                or (arc["from"], arc["to"]) != ("east", "south")):
            raise ValueError(f"wrong physical bindings: {lookup}")
        images = {}
        for directory in ("named", "packed"):
            call("implement", "demo.xum", "--device-data", directory, "--pins", "pins.json",
                 "--out", directory + "-out")
            image = (n.root / (directory + "-out") / "image.bit").read_bytes()
            if image != b"\x6e":
                raise ValueError(f"{directory}: wrong two-input XOR image {image.hex()}")
            images[directory] = image.hex()

        fanout = experiments / "stage185/hardware/fanout"
        (n.root / "fanout").mkdir()
        for name in ("device.toml", "fanout.xum", "pins.json"):
            copy(fanout / name, "fanout/" + name)
        for opt, expected in (("balanced-1", "4f0000"), ("balanced-2", "004e4d")):
            call("implement", "fanout/fanout.xum", "--device-data", "fanout", "--pins",
                 "fanout/pins.json", "--opt", opt, "--seed", "1", "--out", opt)
            report = call("device", "inspect", "--report", opt + "/report.json")
            image = (n.root / opt / "image.bit").read_bytes().hex()
            if image != expected or report["selection"]["profile"] != opt:
                raise ValueError(f"{opt}: wrong selection {image} or explanation {report}")
            images[opt] = image
        return dict(declaration=declaration, bindings=lookup["matches"], images=images, tools=n.tools)
