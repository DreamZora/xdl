"""Collect registered physical clock endpoint controls, without opening the board."""
from argparse import ArgumentParser
from pathlib import Path
import os

from ...evidence_output import save_report
from ..td.reports import require
from ..tddata.boards import PILOT, OTHERS, RESERVE, FRESH
from ..tdpins.compare import run
from .fixtures import source, fixture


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
    collect.add_argument("--group", choices=("initial","more","fixed","routed","unpacked","placed"),required=True)
    control = sub.add_parser("identity")
    for name in ("original","reload","out"):
        control.add_argument("--"+name,type=Path,required=True)
    for key in ("prepare","check"):
        task = sub.add_parser(key)
        task.add_argument("--out",type=Path,required=True)
        task.add_argument("--initial",type=Path,required=True)
        task.add_argument("--more",type=Path)
        task.add_argument("--training",type=Path,nargs=4,required=True)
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
        if args.group in ("unpacked","placed"):
            from .fixtures import ordinary
            text = ordinary(0).replace("    wire global_clk;\n","").replace(
                "    EG_LOGIC_BUFG spine (.i(clk), .o(global_clk));\n","").replace("posedge global_clk","posedge clk")
            adc = fixture("").split("set_inst_assignment")[0]
            if args.group == "placed":
                adc += ("set_inst_assignment {value_reg[0]} {location = x2y3z1;}\n"
                        "set_inst_assignment {value_reg[1]} {location = x2y3z2;}\n")
                args.group = "unpacked"
            return build(args,args.out/"pair",text,adc,False)
        for tile,z,mask in positions("more" if args.group.endswith("more") else "initial"):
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
    for directory, cases in zip(args.training,(PILOT,OTHERS,RESERVE,FRESH),strict=True):
        for design in cases:
            reader.extend(["--ro-bind",(directory/design/"td/design.pnl").resolve(),"/lessons/"+design])
    samples = {}
    for group, root in (("initial",args.initial),("more",args.more)):
        if root is None:
            continue
        for tile,z,mask in positions(group):
            site = tile+"z"+str(z)
            key = site+"-"+str(mask)
            samples[key] = [tile,z,mask]
            reader.extend(["--ro-bind",(root/site/str(mask)).resolve(),"/runs/"+key])
    save_report(args.out/"cases.json",json.dumps(samples)+"\n")
    reader.extend(["--ro-bind",args.out/"cases.json","/cases.json"])
    if args.action=="prepare":
        (args.out/"inputs").mkdir()
        reader.extend(["--bind",args.out/"inputs","/inputs"])
    else:
        for i,folder in enumerate(args.transfers):
            reader.extend(["--ro-bind",folder.resolve(),f"/results/{i}"])
    result = run([*reader,"/usr/bin/python3","-SB","/checks.py"],args.out/"check.log")
    if result.stdout:
        save_report(args.out/"report.json",result.stdout)
    require(result.returncode==0,"clock audit failed")


if __name__ == "__main__":
    raise SystemExit(main())
