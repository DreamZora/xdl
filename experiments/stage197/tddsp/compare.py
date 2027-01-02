"""Offline links between explicit multiplier samples and a native field projection."""
from argparse import ArgumentParser
from itertools import product
import json
import os
from pathlib import Path
from .fixtures import CASES
from ...evidence_output import save_report
from ...stage133bind.sandbox import libs
from ..tdpins.compare import run

HERE = Path(__file__).resolve().parent
PRODUCTS = HERE.parents[1]/"stage190/products"
REV = "82d32371ccb1cbf5413bc7e1ceba75e3b120ebdd256c134e185419b5020ebbd4"


def integer(n, width, negative):
    return n - (1 << width) if negative and n & (1 << (width-1)) else n


def expected(signs, x, y, b):
    a, bb = x + 512*y, b*513
    if signs.startswith("wide"):
        s = signs == "wide_signed"
        return integer(a,18,s)*integer(bb,18,s) % (1 << 36)
    return sum((integer(v,9,s == "s")*integer(b,9,s == "s") % (1 << 18)) << (i*18)
               for i,(v,s) in enumerate(zip((x,y), signs, strict=True)))


def vectors(signs, mode):
    samples = []
    state = {}
    for i, (x, y, b) in enumerate(product((511, 256, 2, 0, 1, 255, 257, 510),repeat=3)):
        value = expected(signs, x, y, b)
        if mode == "none":
            samples.append(dict(inputs=dict(a=x+512*y, b=513*b), expect=dict(q=value)))
        else:
            en = int(i%3 != 1)
            samples.append(dict(inputs=dict(clk=0,en=en,x=x,y=y,b=b)))
            if en:
                state["left"] = value & 262143
            if mode == "first" or en != (mode == "opposite"):
                state["right"] = value >> 18
            edge = dict(inputs=dict(clk=1,en=en,x=x,y=y,b=b))
            if len(state) == 2:
                edge["expect"] = state.copy()
            samples.append(edge)
    return "".join(json.dumps(row)+"\n" for row in samples)


def native(args, root):
    if (args.kit/"revision.txt").read_text().strip() != REV:
        raise ValueError("unexpected kit")
    exe = (args.kit/"xumi").resolve(strict=True)
    prefix = ["--ro-bind",exe,"/xumi", *libs([exe]), "--chdir","/work"]
    for name in ("uu","ss","wide_signed","wide","us","su","restore","pair","first","opposite"):
        signs, mode = CASES[name]
        folder = root/"native"/name
        folder.mkdir(parents=True)
        if mode == "none":
            source = PRODUCTS/"examples/lanes.xum"
            params = dict(WIDE=signs.startswith("wide"), LEFT=signs[0]=="s" or signs=="wide_signed",
                          RIGHT=signs=="ss" or signs=="us")
        else:
            source = HERE/"registered.xum"
            params = dict(SECOND=mode!="first", INVERSE=mode=="opposite")
        flags = [s for key,v in params.items() for s in ("-P", f"{key}={str(v).lower()}")]
        command = [*prefix, "--bind", folder, "/work", "--ro-bind",source,"/top.xum"]
        save_report(folder/"vectors.jsonl", vectors(signs,mode))
        engine = "--sim" if mode == "none" else "--events"
        sim = run([*command,"/xumi","/top.xum",*flags,engine,"vectors.jsonl"], folder/"sim.log")
        if sim.returncode or json.loads(sim.stdout.splitlines()[-1])["checked"] != 512-int(mode=="opposite"):
            raise ValueError("simulation "+name)
        save_report(folder/"sim.jsonl",sim.stdout)
        if mode != "none":
            continue
        prod = run([*command, "--ro-bind", root/"device.toml","/data/device.toml",
                    "--ro-bind",PRODUCTS/"examples/pins.json","/pins.json",
                    "/xumi","implement","/top.xum",*flags,"--device-data","/data","--pins","/pins.json",
                    "--seed","1","--out","delivery"], folder/"implement.log")
        if name in ("us","su"):
            if prod.returncode != 1 or "E_IMPLEMENT" not in prod.stderr or (folder/"delivery").exists():
                raise ValueError("shared-control violation "+name)
        elif prod.returncode or json.loads(prod.stdout)["implementation"] != "native":
            raise ValueError("projection "+name)


def main():
    cli = ArgumentParser(description=__doc__)
    for key in ("kit","direct","out"):
        cli.add_argument("--"+key, required=True,type=Path)
    for key in ("logic","clocked","held","prepared"):
        cli.add_argument("--"+key,type=Path)
    args = cli.parse_args()
    os.umask(0o077)
    root = args.out.resolve()
    root.mkdir()
    reader = ["--ro-bind","/usr","/usr","--symlink","usr/bin","/bin",
              "--symlink","usr/lib","/lib","--symlink","usr/lib64","/lib64",
              "--ro-bind",args.direct.resolve(),"/direct","--chdir","/tmp"]
    for name, file in {"review":HERE/"review.py","reader":HERE/"reader.py","fixtures":HERE/"fixtures.py",
                       "frames":HERE.parent/"td/frames.py","control":HERE.parent/"tdtruth/readback.py",
                       "projection":HERE.parent/"tddata/compare.py","readback":HERE.parent/"tdtruth/readback.py",
                       "check":HERE.parent/"tddata/check.py"}.items():
        reader.extend(["--ro-bind",file,"/"+name+".py"])
    if args.prepared:
        for key in ("logic","clocked","held","prepared"):
            reader.extend(["--ro-bind",getattr(args,key).resolve(),"/"+key])
        verify = run([*reader,"/usr/bin/python3","-SB","/reader.py","verify"],root/"verify.log")
        save_report(root/"summary.json",verify.stdout)
        return verify.returncode
    prepare = run([*reader,"--bind",root,"/data","--ro-bind",PRODUCTS/"device.toml","/template",
                   "--ro-bind",HERE.parent/"tddata/window.toml","/format",
                   "/usr/bin/python3","-SB","/reader.py","train"],root/"train.log")
    if prepare.returncode:
        return prepare.returncode
    native(args,root)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
