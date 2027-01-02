"""Freeze only responses from the alternate physical UART plans."""
from pathlib import Path
import json
import re
import sys

from port_edits import paths, electrical
from frames import check, parse, Difference
from pins import changes, at


def read(root, plan):
    check(json.loads((root/"sample.json").read_bytes())["steps"][0]["exit_code"]==0,"exit")
    log = (root/"td.log").read_text(errors="replace")
    check(not re.search("warning:|error:",log,re.I),"diagnostics")
    check("read_pnl ./original.pnl" in log and "read_adc ./original.adc" in log and
          "bitgen -bit ./design.bit" in log and 'start command "route' not in log,"commands")
    def body(text):
        return re.sub(r"phyID=\d+","phyID",text[text.index("Pnl Version:"):])
    check(body(plan)==body((root/"td/check.pnl").read_text()),"PNL mismatch")
    return parse((root/"td/design.bit").read_bytes(),"yadan_monitor")


def sample(inputs, report):
    runs={}
    for name,source,want in inputs:
        if source not in runs:
            runs[source] = parse(Path("/"+source+".bit").read_bytes(),"yadan_monitor")
        prior = runs[source]
        try:
            data=read(Path("/samples",name,name),want)
        except Difference as exc:
            report[name]=dict(rejected=str(exc))
            continue
        delta=changes(data,prior)
        report[name]=dict(changed=len(delta),cleared=sum(at(prior,p) for p in delta))
        if name.endswith("base") or name=="restore":
            check(not delta,"unmodified")
        yield name,prior,data,delta


if __name__=="__main__":
    output = {}
    try:
        control = paths() if sys.argv[1]=="switches" else electrical()
        observations = {}
        for name,before,after,delta in sample(control,output):
            observations[name] = {p:at(before,p) for p in sorted(delta)}
        with Path("/out/fields.json").open("x") as dst:
            json.dump(observations,dst)
    finally:
        print(json.dumps(output,indent=2))
