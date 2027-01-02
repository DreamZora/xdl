"""Probe actual P23 sinks, not the firmware's pad control constants."""
from pathlib import Path
import json
import re
import sys

from frames import check

ORIGINAL = {
    "d": ("x2y1.f4,x2y1.s1beg3", "x2y0.s1end3,x2y0.a0"),
    "ce": ("x2y2.f7,x2y2.s2beg7", "x2y0.s2end7,x2y0.local5", "x2y0.local5,x2y0.ce0"),
    "rst": ("x2y2.e6end3,x2y2.s2beg3", "x2y0.s2end3,x2y0.sr0"),
}
ALTERNATE = {
    "d": ("x2y1.f4,x2y1.w1beg3", "x1y1.w1end3,x1y1.s1beg2", "x1y0.s1end2,x1y0.e1beg1",
          "x2y0.e1end1,x2y0.a0"),
    "ce": ("x2y2.f7,x2y2.w2beg3", "x1y2.w2mid3,x1y2.s2beg3", "x1y0.s2end3,x1y0.e2beg3",
           "x2y0.e2mid3,x2y0.ce0"),
    "rst": ("x2y2.e6end3,x2y2.s2beg3", "x2y0.s2end3,x2y0.local6", "x2y0.local6,x2y0.sr0"),
}


def line(item):
    return "\t\t\t"+item+";\n"


def modify(text, key):
    start = text
    for i, item in enumerate(ORIGINAL[key]):
        check(text.count(line(item)) == 1, "wrong path "+key)
        text = text.replace(line(item), "".join(map(line, ALTERNATE[key])) if not i else "")
    for pair in ALTERNATE[key]:
        check(text.count(","+pair.split(",")[1]+";\n") == 1, "occupied")
    check(text != start, "no edit")
    return text


def shift(text):
    old = ["x16y18.hspx3l,x5y18.vpbx3b", "x5y18.vpbx3b,x5y0.gclk3",
           "x5y0.gclk3,x5y0.iogclk3", "x5y0.iogclk3,x1y0.osclkswi3"]
    new = ["x16y36.vtk25,x16y18.hpspx0", "x16y18.hpspx0,x16y18.hspx0l",
           "x16y18.hspx0l,x5y18.vpbx0b", "x5y18.vpbx0b,x5y0.gclk0",
           "x5y0.gclk0,x5y0.iogclk0", "x5y0.iogclk0,x1y0.osclkswi3"]
    for i, item in enumerate(old):
        check(text.count(line(item)) == 1, "clock")
        text = text.replace(line(item), "".join(map(line, new)) if not i else "")
    return text


def save(name, text):
    for suffix, content in (("adc",Path("/adc").read_bytes()), ("pnl",text.encode())):
        with Path("/out",name+"."+suffix).open("xb") as out:
            out.write(content)


def controls():
    for key in ORIGINAL:
        plan = Path("/"+key+".pnl").read_text()
        plan = re.sub(r"^(\t+MACRO:)([^\n]+)$",lambda m: m[1]+m[2].upper(),plan,flags=re.M)
        plan = plan.replace("16'h","16'H")
        save(key+"_base", plan)
        save(key+"_other", modify(plan,key))
        if key == "d":
            save("clk_other", shift(plan))
    return dict(cases=7)


if __name__ == "__main__":
    print(json.dumps(controls()))
