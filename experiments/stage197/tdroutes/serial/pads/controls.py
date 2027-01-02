"""Isolated pad declarations and branch controls; no target transfer is used."""
import json
from pathlib import Path
import re
import sys
from frames import check

PREFIX = "x40y20."
REQUESTS = {
    "data": {"d": "e1end3,a1", "ce_other": "e2mid3,ce1", "rst_other": "local0,sr1"},
    "direct": {"sr_in":"e2mid2,local6", "sr":"local6,sr1", "ce_in_other":"e2end6,local5",
               "ce":"local5,ce1", "d_other":"e1end1,a1"},
    "enable": {"ce_in":"e2mid6,local5", "ce":"local5,ce1", "sr_other":"e2mid3,sr1"},
    "different": {"sr_in_other":"w2mid2,local6", "d_other":"local6,a1"},
}
ATTRS = {
    "fall": (52, "OUTSCLKMUX", "INV"), "no_enable":(52,"OUTCEMUX","1"),
    "neg_enable":(52,"OUTCEMUX","INV"), "no_reset":(52,"OUTRSTMUX","0"),
    "neg_reset":(52,"OUTRSTMUX","INV"), "sync":(52,"SRMODE","SYNC"),
    "low":(52,"DO_REGSET","RESET"), "bypass":(52,"DO_DFFMODE","NONE"),
    "drv2":(52,"DRIVE","2"), "drv4":(52,"DRIVE","4"), "drv12":(52,"DRIVE","12"),
    "drv16":(52,"DRIVE","16"), "fast":(52,"SLEWRATE","FAST"),
    "pullup":(52,"PULLMODE","PULLUP"), "pulldown":(52,"PULLMODE","PULLDOWN"),
    "clamp":(52,"PCICLAMP","ON"), "mute":(52,"TSMUX","1"),
    "rx_float":(54,"PULLMODE","NONE"), "rx_hyst":(54,"HYSTERESIS","ON"),
    "rx_clamp":(54,"PCICLAMP","ON"),
}


def plan(name):
    return normalize(Path("/"+name+".pnl").read_text())


def normalize(text):
    check("package EG4S20NG88;" in text and "yadan_monitor\n" in text, "design")
    labels = set(re.findall(r"^\s+MACRO:(.*)$",text,re.M))
    check(len(labels)==len({v.upper() for v in labels}), "macro collision")
    return re.sub(r"^(\t+MACRO:)([^\n]+)$",lambda m:m[1]+m[2].upper(),text,flags=re.M).replace("16'h","16'H")


def replace(text, old, value):
    check(text.count(old)==1 and old!=value, "bad change")
    return text.replace(old,value)


def line(pair):
    a,b = pair.split(",")
    return f"\t\t\t{PREFIX}{a},{PREFIX}{b};\n"


def paths():
    for label,entries in REQUESTS.items():
        original = plan(label)
        yield label+"_base",label,original
        for key,pair in entries.items():
            yield label+"_"+key,label,replace(original,line(pair),"")
            if key in ("sr_in","ce_in"):
                alt = pair.replace("e2mid","w2end")
                yield label+"_parallel",label,replace(original,line(pair),line(alt))


def edit(original,names):
    for item in names:
        pin,field,value = ATTRS[item]
        begin = original.rindex("\n\tinstance ",0,original.index(f"LOCATION:P{pin}\n"))
        end = original.index("\n\t}",begin)
        block = original[begin:end]
        line, = [s for s in block.splitlines() if s.strip().startswith(field+":")]
        new = replace(block,line,"\t\t\t"+field+":"+value)
        original = original[:begin]+new+original[end:]
    return original


REVIEW = {"output":("fall","neg_enable","neg_reset","sync","low"),
               "drive":("drv16","fast","pullup","clamp","mute"),
               "state":("bypass","no_enable","no_reset"),
               "rx":("rx_float","rx_hyst","rx_clamp"),
               "all":("fall","neg_enable","neg_reset","sync","low","drv4","fast","pulldown",
                      "clamp","mute","rx_float","rx_hyst","rx_clamp")}


def electrical(review=False):
    label = "enable" if review else "serial"
    original = plan(label)
    yield "base",label,original
    for name,items in (REVIEW.items() if review else ((k,(k,)) for k in ATTRS)):
        yield name,label,edit(original,items)
    yield "restore",label,original


def omit():
    def remove(text, prefix):
        start = text.index("\n\t"+prefix+"\n")
        end = text.index("\n\t}\n",start)+3
        return text[:start]+text[end:]

    for label in ("serial","direct"):
        text = plan(label)
        bare = remove(text,"net rx_dup_1")
        absent = remove(bare,"instance rx_syn_2")
        absent = replace(absent,"\t\tinput rx x40y35_1 pr35b;\n","")
        yield label+"_base",label,text
        yield label+"_off",label,bare
        yield label+"_unused",label,absent
        yield label+"_restore",label,text


if __name__ == "__main__":
    action = sys.argv[1]
    jobs = paths() if action=="prepare" else omit() if action=="remove" else electrical(action=="review")
    names = []
    for name,_,text in jobs:
        names.append(name)
        folder = Path("/out",name)
        folder.mkdir()
        adc = Path("/serial.adc").read_text()
        if name.endswith("_unused"):
            row, = [x for x in adc.splitlines(keepends=True) if "{rx}" in x]
            adc = replace(adc,row,"")
        for ext,material in (("pnl",text.encode()),("adc",adc.encode())):
            with (folder/(name+"."+ext)).open("xb") as dst:
                dst.write(material)
    print(json.dumps(dict(cases=len(names))))
