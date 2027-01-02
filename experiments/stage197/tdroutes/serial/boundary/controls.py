"""Check each alternate network through the same TD frame and plan readers."""
from pathlib import Path
import re

from detours import variants
from frames import check, parse
from longline import read
from system_check import normalize
from pins import at, changes

TAPS = dict(w2beg0=(40,13,"q0"), s6beg1=(40,35,"q1"), e6beg1=(40,29,"s6end1"),
            clk0=(36,25,"local3"), e7=(36,22,"s2mid3"))
REPLACEMENTS = dict(key=dict(w2beg0=None), turn=dict(e6beg1=None),
                    start=dict(s6beg1=None,e6beg1="e2end1"), local=dict(clk0="local5"),
                    pin_mid=dict(e7="w2mid4"),pin_end=dict(e7="w2end3"))


def comparable(text):
    return re.sub(r"phyID=\d+", "phyID", normalize(text[text.index("Pnl Version:"):]))


def audit(model, words, locate, shift, report):
    def select(image,dst,x,y,source):
        base = locate(f"x{x}y{y}z0")[0]+(shift if x==40 else 0)
        observed = [at(image,base+p) for p in model[dst]]
        expected = words[dst][0,0,source] if source is not None else [0]*len(observed)
        check(observed==expected, "independent intervention "+dst+" "+str(source))
        return {base+p:v for p,v in zip(model[dst],observed,strict=True)}

    stats = report["interventions"] = {}
    for label, pin in (("vendor",False),("pins",True)):
        for case,name,text in variants(pin):
            root = Path("/"+label,name)
            log = (root/"td.log").read_text(errors="replace").lower()
            check(read(root/"sample.json")["steps"][0]["exit_code"]==0 and "warning:" not in log and
                  "error:" not in log and "read_adc ./original.adc" in log, "TD status")
            check(comparable(text)==comparable((root/"td/check.pnl").read_text()),"reloaded "+name)
            old = parse(Path("/"+case+".bit").read_bytes(),"yadan_monitor")
            image = parse((root/"td/design.bit").read_bytes(),"yadan_monitor")
            diff = changes(image,old)
            stats[label+"-"+name] = tally = dict(total=len(diff))
            if name not in REPLACEMENTS:
                check(not diff,"restoration")
                continue
            count = 0
            for dst,(x,y,source) in TAPS.items():
                if (dst=="clk0") != (case=="other"):
                    continue
                after = REPLACEMENTS[name].get(dst,source)
                before = select(old,dst,x,y,source)
                actual = select(image,dst,x,y,after)
                changed = {p for p,v in before.items() if actual[p]!=v}
                check(before.keys() & diff == changed and bool(changed)==(after!=source),"unexpected overlap")
                count += len(changed)
            tally["affected"] = count
    extra = []
    for i,(x,y) in enumerate(((25,25),(25,26),(17,31)),1):
        label=f"x{x}y{y}"
        text=Path(f"/c{i}.pnl").read_text()
        check(text.count(f"{label}.local5,{label}.clk0;")==1 and
              text.count(f"{label}.clk0,{label}.n1beg2;")==1,"different outlet")
        frame=parse(Path(f"/c{i}.bit").read_bytes(),"yadan_monitor")
        extra.append(len(select(frame,"clk0",x,y,"local5")))
    report["crosschecks"] = extra
