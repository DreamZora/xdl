"""Select off-target observations by route type, never by a configuration address."""
from collections import defaultdict
import json
from pathlib import Path

from frames import check
from survey import keys

TEST = {
    "d0":["local5","local4","f6"], "b0":["f4","local6","local7","s2end5"],
    "a1":["n2end6"], "a3":["e2mid4"], "b5":["s2mid1"], "mi2":["n2end0"],
    "w2beg6":["f6","n2mid6"], "n2beg4":["e2mid4"], "n2beg2":["e1end0"]}


def classes():
    return {(dst,(-1 if dst=="a3" else 0,0,src)) for dst,inputs in TEST.items() for src in inputs}


def point(xy,src):
    x,y=map(int,xy[1:].split("y"))
    return f"x{x+src[0]}y{y+src[1]}"


def jobs():
    allowed = classes()
    options = defaultdict(list)
    labels = json.loads(Path("/history.json").read_bytes())
    check(len(set(labels))==len(labels)==233 and "yadan_monitor/timing-23" not in labels, "layouts")
    for i in range(len(labels)):
        for xy,dst,src in keys(Path("/plans",str(i)).read_text()):
            x,y=map(int,xy[1:].split("y"))
            if (dst,src) in allowed and 0<x<40 and 0<y<71 and x%8:
                options[dst,src].append((i,xy))
    selected = defaultdict(dict)
    for j,key in enumerate(sorted(allowed)):
        choices = options[key]
        check(choices,"no observation")
        a = min(choices)
        rest = [(i,xy) for i,xy in choices if i!=a[0] and xy!=a[1]]
        if not rest:
            rest = [(i,xy) for i,xy in choices if i!=a[0]]
        check(rest,"single file")
        b = max(rest)
        for i,xy in (a,b):
            selected[i][f"cut{j}"] = xy,key
    return selected


def edit(text, chosen):
    text = text[text.index("Pnl Version:"):]
    if chosen:
        xy,(dst,src) = chosen
        line = f"\t\t\t{point(xy,src)}.{src[2]},{xy}.{dst};\n"
        check(text.count(line)==1, "unmatched single edge")
        text = text.replace(line,"")
    return text


def controls(group):
    return {"base":None,**group,"restore":None}


def main():
    requests = jobs()
    count = 0
    for i,group in requests.items():
        for name,selection in controls(group).items():
            tag = f"s{i:03d}_{name}"
            text = edit(Path("/plans",str(i)).read_text(), selection)
            with Path("/out",tag+".pnl").open("x") as out:
                out.write(text)
            with Path("/out",tag+".adc").open("xb") as out:
                out.write(Path("/adc",str(i)).read_bytes())
            count += 1
    print(json.dumps(dict(layouts=len(requests),ordinary_controls=count)))


if __name__=="__main__":
    main()
