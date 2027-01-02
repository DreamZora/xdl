"""Ground the previously absent input, or switch its D source. Do not touch the target."""
from pathlib import Path
import re

if not __package__:
    from frames import check

TRIALS = ("timing-14", "runtime-17", "area-1")
RESET = {"timing-6":(36,26), "timing-41":(34,30), "timing-20":(37,25), "area-12":(33,23)}
LOCAL = {"timing-13":(31,27,0), "timing-6":(36,20,6)}


def local(text, case, kind):
    x,y,lane = LOCAL[case]
    site = f"x{x}y{y}"
    for z in range(4):
        check(f"{site}.local{lane},{site}.sr{z};" in text, "local tap")
        part, = [b.split("\n\t}")[0] for b in text.split("\n\tinstance ")[1:]
                 if f"location {site}_{z};" in b.split("\n\t}")[0]]
        check("SRMUX:SR\n" in part and "SRMODE:ASYNC" in part, "original enable")
        if kind in ("INV","0"):
            text = text.replace(part,part.replace("SRMUX:SR\n","SRMUX:"+kind+"\n"))
    return text


def reset(text, case, kind):
    x,y = RESET[case]
    tag = f"x{x}y{y}"
    alias = f"x{x}y{y-1}.n2mid3" if case=="area-12" else tag+".n2end3"
    check(alias+","+tag+".sr1;" in text and tag+".sr1,"+tag+".slice[1].sr;" in text, "SR1")
    cell, = [p.split("\n\t}")[0] for p in text.split("\n\tinstance ")[1:]
             if "location "+tag+"_1;" in p.split("\n\t}")[0]]
    check("SRMUX:SR\n" in cell and "SRMODE:ASYNC\n" in cell and "model mslice;" in cell,
          "original reset")
    if case=="area-12":
        check("REG0_SD:F\n" in cell and "REG1_SD:F\n" in cell,"F pair")
    mode = "SR" if kind=="restore" else kind
    return text.replace(cell,cell.replace("SRMUX:SR\n","SRMUX:"+mode+"\n"))


def identity(text):
    net = text.split("\n\tnet primed\n")[1].split("\n\t}")[0]
    (x,y), = re.findall(r"x(\d+)y(\d+)\.slice\[1\]\.q\[0\],", net)
    tag = f"x{x}y{y}"
    start = text.index("\n\tinstance observing_reg_syn_4\n")
    end = text.index("\n\t}",start)
    cell = text[start:end]
    check("REG0_SD:MI\n" in cell and "location "+tag+"_1;" in cell
          and tag+".slice[1].mi[0]" not in text, "absent MI2")
    return x,y,tag,cell


def edit(text, kind):
    x,y,tag,cell = identity(text)
    if kind=="F":
        return text.replace(cell,cell.replace("REG0_SD:MI\n","REG0_SD:F\n"))
    if kind=="ground":
        old = text.split("\n\tnet status_byte[1]\n")[1].split("\n\t}")[0]
        check(".gnd," in old and old.count("\n\t\tpin\n")==1 and old.count("\n\t\troute\n")==1, "ground")
        pin = f"\t\t\tobserving_reg_syn_4, mi[0], [{x},{y}] ;\n"
        wire = f"\t\t\t{tag}.mi2,{tag}.slice[1].mi[0];\n\t\t\t{tag}.gnd,{tag}.mi2;\n"
        ground = old.replace("\n\t\tpin\n\t\t{\n","\n\t\tpin\n\t\t{\n"+pin)
        ground = ground.replace("\n\t\troute\n\t\t{\n","\n\t\troute\n\t\t{\n"+wire)
        check(len(ground)==len(old)+len(pin)+len(wire),"ground edit")
        return text.replace(old,ground)
    check(kind in ("baseline","restore"),"unknown edit")
    return text


def generate():
    for case in TRIALS:
        before = Path("/plans",case).read_text()
        for kind in ("baseline","F","ground","restore"):
            with Path("/out",case+"-"+kind+".pnl").open("x") as f:
                f.write(edit(before,kind))


if __name__=="__main__":
    if Path("/plans/timing-6").exists():
        group = LOCAL if Path("/plans/timing-13").exists() else RESET
        modify = local if group is LOCAL else reset
        for case in group:
            for kind in ("SR","INV","0","restore"):
                with Path("/out",case+"-"+kind+".pnl").open("x") as f:
                    f.write(modify(Path("/plans",case).read_text(),case,kind))
    else:
        generate()
