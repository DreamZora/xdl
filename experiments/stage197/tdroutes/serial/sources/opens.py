"""Choose three non-target locations per probe by physical predecessor spelling."""
from collections import defaultdict
import json
from pathlib import Path

from frames import check
from skip import skip
from tiles import split

# Only the routing question. No target transmission, address or value.
PROBES = [
    ("d0",(0,0,"fx7")), ("d0",(0,0,"q6")), ("d0",(0,1,"s2mid1")),
    ("a1",(0,0,"e2end6")), ("a5",(0,0,"q5")),
    ("n2beg2",(-1,0,"e2mid2")), ("e6beg2",(0,0,"n6end2"))]
OFFSITE = {2:{"c23-1":"x26y26_d0","c23-2":"x18y32_d0"},3:{"c44-1":"x19y31_a1"}}


def read(path):
    return json.loads(Path(path).read_bytes())


def positions():
    return {k.partition("_")[0]:v["base"] for k,v in read("/coordinates.json")["settings"].items()
            if k.endswith("_clk0")}


def samples(index):
    cases = index["cases"]
    check(len(set(cases))==len(cases)==233 and "yadan_monitor/timing-23" not in cases, "layouts")
    jobs = defaultdict(dict)
    for j in (2,3,6,4,5,1,0):
        name,key = PROBES[j]
        selected = dict(OFFSITE.get(j,{}))
        available = [(str(i),dst) for src,i,_,dst,_ in index["rows"][name] if tuple(src)==key
                     and cases[i].startswith("yadan_monitor/")]
        for label,dst in sorted(available,key=lambda x:(x[0] not in jobs,x)):
            if len(selected)==3:
                break
            if label not in selected and dst not in selected.values():
                selected[label]=dst
        check(len(set(selected.values()))==3,"missing controls")
        for label,dst in selected.items():
            jobs[label][j]=dst
    return jobs


def plans(label,jobs):
    text = Path("/inputs",label+".pnl").read_text()
    text = text[text.index("Pnl Version:"):]
    yield "base",text
    for j,dst in jobs.items():
        x,y,name = split(dst)
        owner,(dx,dy,source) = PROBES[j]
        check(owner==name, "wrong endpoint")
        line = f"x{x+dx}y{y+dy}.{source},x{x}y{y}.{name}"
        yield "cut"+str(j),skip(text,[line])
    yield "restore",text


def main():
    jobs = samples(read("/index.json"))
    adc, = {p.read_bytes() for p in Path("/inputs").glob("*.adc")}
    check(b"LOCATION=P34" in adc and b"LOCATION=P52" in adc,"serial pinout")
    count = 0
    for label,group in jobs.items():
        for role,text in plans(label,group):
            with Path("/out",label+"_"+role+".pnl").open("x") as f:
                f.write(text)
            with Path("/out",label+"_"+role+".adc").open("xb") as f:
                f.write(adc)
            count += 1
    print(json.dumps(dict(layouts=len(jobs),opens=sum(map(len,jobs.values())),files=count)))


if __name__=="__main__":
    main()
