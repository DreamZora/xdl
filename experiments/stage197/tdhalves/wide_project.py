"""Derive wider declared table fields from previously observed LUT4 positions."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path
import sys

if __package__:
    from ...stage133bind.sandbox import libs
    from ...evidence_output import save_report
    from ..tdpins.compare import run
    from ..tddata.compare import REVISION
    from .fixtures import edits
else:
    from frames import check


CONFIGS = {"z2": (2,), "z3": (3,), "pair": (2,3)}


def project(name, slices):
    template = Path("/template").read_text()
    fields = json.loads(Path("/fields.json").read_text())
    shift = json.loads(Path("/shift.json").read_text())["x3y54"]
    rows = json.loads(Path("/prediction.json").read_text())["rows"]["x3y54z0"]
    ports = list("abcdef" if len(slices) == 1 else "abcdefg")
    outputs = ["q"+str(z) for z in slices]
    if len(slices) == 2:
        outputs.append("q")
    header = template.split("resources = ")[0].replace("isolated-halves-r1","wide-r1")
    recipe = template[template.index("[recipe]"):template.index("[modes.lookup]")]
    wires = [*ports, "y", *outputs]
    inventory = [*ports, "y", *outputs]
    sections = []
    pins = dict(zip(ports, ["2","3","4","5","11","12","13"]))
    pins["y"] = "10"
    for i, (pin,pad) in enumerate(pins.items()):
        sections.append(f'[[sites]]\nname="io_{pin}"\nx=0\ny={i}\nmode="{"send" if pin=="y" else "read"}"'
                        f'\npad="{pad}"\nresources=["{pin}"]\npins={{"{"sense" if pin=="y" else "drive"}"="{pin}"}}')

    def table(label, sources, addresses):
        check(len(addresses) == 1 << len(sources), "row count")
        order = [f"i{i}" for i in range(len(sources))]
        sections.append(f'[modes.{label}]\nrole="logic"\ninputs={json.dumps(order)}\noutput="o"\nresult="r"'
                        f'\nnodes=[{{name="r",op="table",address={json.dumps(order)},offsets={json.dumps(addresses)}}}]')
        mapping = [f'o="{label}"']
        for pin, driver in zip(order, sources, strict=True):
            wire = f"{label}_{pin}"
            wires.append(wire)
            mapping.append(f'{pin}="{wire}"')
            if driver:
                sections.append(f'[[switches]]\nname="{wire}"\nfrom="{driver}"\nto="{wire}"\nwrites=[]')
        sections.append(f'[[sites]]\nname="{label}"\nmode="{label}"\nresources=["{label}"]\n'
                        f'x=1\ny=1\nbase=0\npins={{{",".join(mapping)}}}')

    for z in slices:
        addresses = [pos+shift for lane in range(2) for kind in "FG" for pos in fields[f"z{z}_{kind}{lane}"]]
        table(f"q{z}", "abcdef", addresses)
    if len(slices) == 2:
        table("q", ["g","q2","q3",None], rows)
    sections.append(f'[[switches]]\nname="exit"\nfrom="{outputs[-1]}"\nto="y"\nwrites=[]')
    text = header+f"wires={json.dumps(wires)}\nresources={json.dumps(inventory)}\n"+recipe+"\n\n".join(sections)
    dest = Path("/model")/name
    dest.mkdir()
    for filename, content in (("device.toml",text), ("pins.json",json.dumps(dict(
            part="observed_table", package="local_window", pins=pins)))):
        with (dest/filename).open("x") as f:
            f.write(content + "\n")


def main():
    cli = ArgumentParser(description=__doc__)
    for arg in ("prepared", "predictions", "out", "kit"):
        cli.add_argument("--"+arg, type=Path, required=True)
    cli.add_argument("--scope", choices=("all",*CONFIGS), default="all")
    args = cli.parse_args()
    if (args.kit/"revision.txt").read_text().strip() != REVISION:
        cli.error("expected " + REVISION)
    os.umask(0o077)
    out = args.out.resolve()
    out.mkdir()
    model = out/"model"
    model.mkdir()
    source = args.prepared.resolve()
    here = Path(__file__).resolve().parent
    reader = ["--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
              "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
              "--ro-bind", here/"wide_project.py", "/wide_project.py", "--ro-bind", here.parent/"td/frames.py", "/frames.py",
              "--ro-bind", source/"fields.json", "/fields.json",
              "--ro-bind", source/"model/shift.json", "/shift.json",
              "--ro-bind", args.predictions.resolve()/"prediction.json", "/prediction.json",
              "--bind", model, "/model", "--ro-bind", source/"template", "/template", "--chdir", "/tmp"]
    proc = run([*reader, "/usr/bin/python3", "-SB", "/wide_project.py"], out/"prepare.log")
    if proc.returncode:
        return proc.returncode
    exe = (args.kit/"xumi").resolve(strict=True)
    producer = ["--ro-bind", exe, "/xumi", *libs([exe])]
    for name, slices in CONFIGS.items():
        if args.scope not in ("all", name):
            continue
        n = 5+len(slices)
        for case, mask in edits(n).items():
            work = out/"native"/name/case
            work.mkdir(parents=True)
            proc = run([*producer, "--ro-bind", model/name, "/data",
                        "--ro-bind", here/f"truth{n}.xum", "/top.xum", "--bind", work, "/work",
                        "--chdir", "/work", "/xumi", "implement", "/top.xum", "-P", f"T={mask}",
                        "--device-data", "/data", "--pins", "/data/pins.json", "--seed", "1", "--out", "delivery"],
                       work/"stderr.log")
            if proc.returncode or json.loads(proc.stdout)["implementation"] != "native":
                raise ValueError(f"failed projection: {name} {case}")
    return 0


if __name__ == "__main__":
    if __package__:
        raise SystemExit(main())
    for name, slices in CONFIGS.items():
        project(name, slices)
