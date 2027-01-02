"""Read only the isolated TD runs, independent expectations and native outputs."""
from itertools import product
import json
from pathlib import Path
import re
import sys
from control import delta, payload, reject
from fixtures import CASES, pins
from frames import check
import projection


def control(case):
    root = Path("/direct" if case in ("raw_00","raw_01","raw_10","raw_11","full_00") else "/held")/case
    check(json.loads((root/"sample.json").read_text())["steps"][0]["exit_code"] == 0,"exit")
    log = (root/"td.log").read_text(errors="replace")
    check("WARNING:" not in log and "ERROR:" not in log, "physical diagnostics")
    text = (root/"td/design.pnl").read_text().split("Pnl Version:")[1]
    sa,sb = case[-2:] if case != "raw_restore" else "00"
    width = 18 if case.startswith("full") else 9
    for field, value in (("SIGNEDAMUX",sa),("SIGNEDBMUX",sb),("MODE",f"MULT{width}X{width}C"),
                         ("SOURCEAMUX","1"),("SOURCEBMUX","1")):
        item = "\t"+field+":"+value+"\n"
        check(text.count(item)==1, "control "+field)
        text = text.replace(item, "\t"+field+"\n")
    return text, payload((root/"td/design.bit").read_bytes())


def bit(blocks, index):
    frame, where = divmod(index, 3904)
    return blocks[frame][where // 8] >> (7-where%8) & 1


def calibrate():
    base, original = control("raw_00")
    mapping = []
    for name in ("full_00","raw_10","raw_01"):
        view, image = control(name)
        check(view == base, "placement and ordered nets")
        (frame, change), = delta(image,original).items()
        check(change.bit_count()==1, "single change "+name)
        index = (frame+1)*3904-change.bit_length()
        mapping.append((index, bit(image,index)))
    check(len(set(i for i,_ in mapping)) == 3, "unique controls")
    return mapping


def train():
    mapping = calibrate()
    def substitute(m):
        idx = int(m[1])
        if idx >= 3:
            return ""
        addr, one = mapping[idx]
        level = one if m[2]=="true" else one^1
        return "{bit="+str(addr)+",value="+str(bool(level)).lower()+"}"
    base = Path("/template").read_text()
    base = re.sub(r"\{bit=(\d),value=(true|false)\}",substitute,base)
    base = re.sub(r"(?:, )+\]","]",base)
    base = base.replace("bits = 8","bits = 4915136").replace("ones = [0, 1, 2]","ones = []")
    base = base.replace("product-r1","controls-only-r1")
    recipe = Path("/format").read_text().split("[recipe]")[1].split("[modes.read]")[0]
    base = base.split("[recipe]")[0]+"[recipe]"+recipe+"[modes.drive]"+base.split("[modes.drive]")[1]
    with Path("/data/device.toml").open("x") as f:
        f.write(base)
    predicted = {name:[one if v else one^1 for v,(_,one) in zip(vals,mapping,strict=True)]
                 for name,vals in (("full_10",[1,1,0]),("full_01",[1,0,1]),("full_11",[1,1,1]),
                                   ("raw_restore",[0,0,0]))}
    with Path("/data/forecast.json").open("x") as f:
        json.dump(predicted,f)


if __name__ == "__main__" and sys.argv[1]=="train":
    train()
