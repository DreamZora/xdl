"""Source and oracle inputs shared by both builds in stage 74. No compiler runs here."""
from itertools import islice
from pathlib import Path
from tempfile import mkdtemp

from ..evidence import read_json
from ..n4b import board as conv, generate as n4b
from ..r6c import generate as r6c, system as dma
from ..r8 import generate as r8, system as mcu
from ..r8.hardware import pins
from ..r8.hardware.test_archive import render, trace
from ..stage7d.measure import digest
from ..stage39b.shared import prepare
from ..stage60ram import cycles

ARCHIVE_REVISION = "e0ba2fd079c59acfd4f9f1e84762478dbb7d99d1fbbd714d07f71ca076f5caa6"
LENGTHS = dict(r6c=3031, n4b=8153, r8=24001, ram=9546)
PREFIX = 2048


def _archive(name):
    return read_json(ARCHIVE_REVISION, f"experiments/{name}/results.json")


def _board(folder):
    archive = _archive("r8/hardware")
    for key, suffix in (("sources", "*.xdl"), ("images", "*.hex")):
        if {p.name: digest(p) for p in folder.glob(suffix)} != archive["project"][key]:
            raise ValueError(f"R8 {key} changed since hardware replay")
    samples = render(archive["observed"])
    if pins.inspect(trace(samples)) != archive["observed"]:
        raise ValueError("failed to reproduce the R8 external pin trace")
    pad = 0
    for n, bits in enumerate(samples):
        inputs = dict(sys_clk=n & 1, io_clk=mcu.clock(n, False), rst_n=int(n > 0), gpio_i=pad)
        output = dict(zip(pins.OUTPUTS, map(int, bits), strict=True))
        pad = output["gpio_o"] & output["gpio_oe"]
        yield inputs, output, None


def _materialize(name, folder):
    if name == "r8":
        return r8.materialize(folder, mode="handoff", debug=False), _board(folder)
    if name == "ram":
        prepare(folder, 256, manual=True)
        expected = _archive("stage60ram")["inputs"]
        # Compare the generated source bytes under the recorded RAM filename.
        for path, key in (("Ram.xum", "Ram.xdl"), ("data.hex", "data.hex")):
            if digest(folder / path) != expected[key]:
                raise ValueError(f"RAM {path} changed since 60ram")
        return (["Ram.xum", "--image", "DATA=data.hex"],
                ((inputs, after, before) for _, inputs, before, after in cycles()))
    if name == "r6c":
        profile = "pipe/race"
        _, _, args = r6c.materialize(folder, "pipe", "race")
        samples = dma.reference("pipe", "race")
    elif name == "n4b":
        profile = "irq"
        _, _, args = n4b.materialize(folder, profile)
        # Match N4b's original deterministic JSON pin order, including scan rows.
        samples = ((inputs, dict(sorted(post.items())), dict(sorted(pre.items())) if pre else None)
                   for inputs, post, pre in conv.trace(profile))
    else:
        raise ValueError(name)
    if digest(folder / "project.json") != _archive(name)["projects"][profile]["manifest_sha256"]:
        raise ValueError(f"{name} project or initial images changed")
    return args, samples


def _project(folder, args):
    libs, images = [], {}
    for flag, value in zip(args[1::2], args[2::2], strict=True):
        if flag == "--lib":
            libs.append(str(folder / value))
        elif flag == "--image":
            key, path = value.split("=", 1)
            images[key] = str(folder / path)
        else:
            raise ValueError(f"unhandled project option {flag}")
    return dict(top=str(folder / args[0]), libs=libs, params={}, images=images)


def build(work: Path, compiler: Path, *, full=False, before=False) -> dict[str, dict]:
    """Return the same independent workload for every compiler. Caller owns work."""
    compiler.resolve(strict=True)
    work.mkdir(parents=True, exist_ok=True)
    root = Path(mkdtemp(dir=work.resolve(), prefix="systems-"))
    result = {}
    for name, size in LENGTHS.items():
        folder = root / name
        folder.mkdir()
        args, source = _materialize(name, folder)
        rows = []
        for inputs, post, pre in (source if full else islice(source, PREFIX)):
            row = dict(inputs=inputs.copy(), expect=post.copy())
            if before and pre is not None:
                row["before"] = pre.copy()
            rows.append(row)
        if len(rows) != (size if full else PREFIX):
            raise ValueError(f"{name} produced {len(rows)} observations")
        result[name] = dict(**_project(folder, args), events=name == "r8", rows=rows)
    return result
