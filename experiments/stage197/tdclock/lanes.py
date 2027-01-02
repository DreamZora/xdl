"""Collect registered physical clock endpoint controls, without opening the board."""
from argparse import ArgumentParser
from pathlib import Path
import os

from ...evidence_output import save_report
from ..td.reports import require
from ..tddata.boards import PILOT, OTHERS, RESERVE, FRESH
from ..tdpins.compare import run
from .fixtures import source, fixture


LOCAL = {
    "x15y29": ("x15y29z0", "x15y29z2"),
    "x17y8": ("x17y8z0", "x17y8z2"),
    "x2y2": ("x2y2z1", "x2y2z2"),
    "x19y31": ("x19y31z1", "x19y31z2"),
}
REMOTE = {key: ("x2y3z1", tile+"z2") for key, tile in
          (("column","x2y2"), ("neighbor","x3y2"), ("vertical","x15y29"),
           ("horizontal","x17y8"), ("diagonal","x19y30"))}
REMOTE["east"] = ("x19y30z1", "x19y31z2")
DIVIDER = {"x3y1": ("x3y1z1", "x3y1z2"), "x3y3": ("x3y3z1", "x3y3z2"),
           "x15y8": ("x15y8z1", "x15y9z2")}
GROUPS = dict(local=LOCAL, remote=REMOTE, divider=DIVIDER)


def positions(group):
    for tile in ("x2y3","x3y2","x19y30"):
        for z in range(4):
            for mask in (0,63):
                if (group == "initial") == (tile == "x2y3" and z == 0 and mask == 0):
                    yield tile, z, mask


def main():
    cli = ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="action",required=True)
    collect = sub.add_parser("collect")
    for field in ("out","td-root","license-dir"):
        collect.add_argument("--"+field,type=Path,required=True)
    collect.add_argument("--group", choices=("initial","fixed","routed","unpacked","placed","pairs",*GROUPS),required=True)
    control = sub.add_parser("identity")
    for name in ("original","reload","out"):
        control.add_argument("--"+name,type=Path,required=True)
    for key in ("variants","check"):
        task = sub.add_parser(key)
        task.add_argument("--out",type=Path,required=True)
        task.add_argument("--initial",type=Path,required=True)
        if key=="variants":
            task.add_argument("--training",type=Path,nargs=4,required=True)
            task.add_argument("--more",type=Path)
            task.add_argument("--transfers",type=Path,nargs="+")
            task.add_argument("--fanout", choices=GROUPS)
        if key == "check":
            task.add_argument("--transfers",type=Path,nargs="+",required=True)
    args = cli.parse_args()
    os.umask(0o077)
    args.out = args.out.resolve()
    if args.action == "collect" and any(args.out.is_relative_to(p.resolve()) for p in (args.td_root,args.license_dir)):
        cli.error("keep outputs separate from TD")
    args.out.mkdir()
    if args.action == "collect":
        from .__main__ import build
        if args.group in ("unpacked","placed","pairs",*GROUPS):
            from .fixtures import ordinary
            text = ordinary(0).replace("    wire global_clk;\n","").replace(
                "    EG_LOGIC_BUFG spine (.i(clk), .o(global_clk));\n","").replace("posedge global_clk","posedge clk")
            adc = fixture("").split("set_inst_assignment")[0]
            if args.group == "unpacked":
                return build(args,args.out/"pair",text,adc,False)
            group = args.group
            args.group = "unpacked"
            if group in GROUPS:
                for key, sites in GROUPS[group].items():
                    placed = adc+"".join(f"set_inst_assignment {{value_reg[{i}]}} {{location = {site};}}\n"
                                         for i, site in enumerate(sites))
                    if build(args, args.out/key, text, placed, False):
                        return 1
                return 0
            for key,(tile,lanes) in pairs().items():
                if (key=="pair") != (group=="placed"):
                    continue
                placed = adc+"".join(f"set_inst_assignment {{value_reg[{i}]}} {{location = {tile}z{z};}}\n"
                                     for i,z in enumerate(lanes))
                if build(args,args.out/key,text,placed,False):
                    return 1
            return 0
        for tile,z,mask in positions("initial"):
            site = tile+"z"+str(z)
            extra = "set_inst_assignment {spine} {location = x15y1z0;}\n" if args.group == "fixed" else ""
            text = source(z,mask)
            if args.group.startswith("routed"):
                text = "\n".join(row for row in text.splitlines()
                                 if "wire global_clk" not in row and "EG_LOGIC_BUFG" not in row)
                text = text.replace(".clk(global_clk)",".clk(clk)")+"\n"
            if build(args, args.out/site/str(mask), text, fixture(site)+extra,z>=2):
                return 1
        return 0
    import json
    src = Path(__file__).resolve().parent.parent
    reader = ["--ro-bind","/usr","/usr","--symlink","usr/bin","/bin",
              "--symlink","usr/lib","/lib","--symlink","usr/lib64","/lib64","--chdir","/tmp"]
    for script,path in dict(frames="td/frames",readback="tdtruth/readback",checks="tdclock/lane_check",
                            trees="tdroutes/trees",pins="tdpins/readback",projection="tddata/compare",
                            check="tddata/check",graph="tdgraph/readback",controls="tdtruth/readback",
                            same="tdroutes/same",audit="tdroutes/audit").items():
        reader.extend(["--ro-bind",src/(path+".py"),"/"+script+".py"])
    if args.action == "identity":
        reader.extend(["--ro-bind", args.original.resolve()/"pair", "/unpacked",
                       "--ro-bind", args.reload.resolve()/"design", "/repeat"])
        result = run([*reader, "/usr/bin/python3", "-SB", "/checks.py"],args.out/"check.log")
        if result.stdout:
            save_report(args.out/"report.json",result.stdout)
        require(result.returncode==0, "inferred clock audit failed")
        return
    if args.action=="variants":
        for directory, cases in zip(args.training,(PILOT,OTHERS,RESERVE,FRESH),strict=True):
            for design in cases:
                reader.extend(["--ro-bind",(directory/design/"td/design.pnl").resolve(),"/lessons/"+design])
        samples = pairs()
        if args.fanout:
            samples = GROUPS[args.fanout]
        elif args.more is None:
            samples = {"pair":samples["pair"]}
        for name in samples:
            root = args.initial if args.fanout or name=="pair" else args.more
            reader.extend(["--ro-bind",(root/name).resolve(),"/runs/"+name])
        save_report(args.out/"cases.json",json.dumps(samples)+"\n")
        reader.extend(["--ro-bind",args.out/"cases.json","/cases.json"])
    else:
        reader.extend(["--ro-bind",args.initial.resolve()/"x2y3z0/0","/runs/x2y3z0-0"])
    if not args.transfers:
        (args.out/"inputs").mkdir()
        reader.extend(["--bind",args.out/"inputs","/inputs"])
    else:
        for i,folder in enumerate(args.transfers):
            reader.extend(["--ro-bind",folder.resolve(),f"/results/{i}"])
    result = run([*reader,"/usr/bin/python3","-SB","/checks.py"],args.out/"check.log")
    if result.stdout:
        save_report(args.out/"report.json",result.stdout)
    require(result.returncode==0,"clock audit failed")


def pairs():
    return {("pair" if tile=="x2y3" and lanes=="12" else tile+"-"+lanes):(tile,lanes)
            for tile in ("x2y3","x3y2","x19y30") for lanes in ("12","03")}


if __name__ == "__main__":
    raise SystemExit(main())
