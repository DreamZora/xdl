"""Ground the previously absent input, or switch its D source. Do not touch the target."""
from pathlib import Path
import re

if not __package__:
    from frames import check

TRIALS = ("timing-14", "runtime-17", "area-1")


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
    generate()
