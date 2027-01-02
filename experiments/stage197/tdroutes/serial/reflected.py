"""Test two candidate exit spellings against non-target monitor layouts only."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

SAMPLES = (("others-eede0e55","timing-1"), ("serial-78ce7a43","timing-6"),
           ("routing-c12d9068","timing-18"))
WIRE = "x40y29_e6beg1"
TARGET = "x35y29_s2beg1"
ALIAS = "x35y29.w6end1"
MID = "x38y29.w6mid1"


def main():
    from ....evidence_output import save_report
    from ...td.reports import require
    from ...tdpins.compare import run
    from ...tdcarry.joint import mount
    from ..divider.__main__ import learn, mounts

    cli = ArgumentParser(description=__doc__)
    for name in ("archive","out","review"):
        cli.add_argument("--"+name,required=True,type=Path)
    cli.add_argument("--vendor",type=Path)
    args = cli.parse_args()
    os.umask(0o077)
    args.archive = args.archive.resolve(strict=True)
    args.out = args.out.resolve()
    args.out.mkdir()
    args.action = learn
    cmd = mounts(args)
    mount(cmd,Path(__file__),"reflected.py")
    mount(cmd,Path(__file__).resolve().parents[1]/"alias/turn.py","turn_alias.py")
    mount(cmd,args.review/"data/extended.json","extended.json")
    mount(cmd,args.archive/"td/20270101-066b90fb/yadan_monitor/timing-1/inputs/top.adc","pins.adc")
    for i,(cohort,label) in enumerate(SAMPLES):
        source = args.original/cohort/"yadan_monitor"/label/"td"
        mount(cmd,source/"design.pnl",str(i)+".pnl")
        if args.vendor:
            mount(cmd,source/"design.bit",str(i)+".bit")
    if args.vendor:
        mount(cmd,args.vendor,"vendor")
    (args.out/"data").mkdir()
    proc = run([*cmd,"--bind",args.out/"data","/out","/usr/bin/python3","-SB","/reflected.py"],
               args.out/"worker.log")
    save_report(args.out/"report.json",proc.stdout)
    require(proc.returncode==0,"alias inspection")


def scan(report):
    from frames import check,parse
    import gaps
    import learn
    from pins import at,changes
    from trees import edges
    from turn_alias import normalize

    profiles,locate = gaps.install()
    learn.extend(profiles)
    codes = profiles["s2beg1"]
    word = codes[0,0,"w6end1"]
    check({k for k,c in codes.items() if c==word}=={(0,0,"w6end1"),(3,0,"w6mid1")},"code group")
    candidates = []
    with Path("/full.dmp").open() as stream:
        for line in stream:
            src,_,values = line.partition(":")
            if TARGET in values:
                candidates.extend(src for d in values.split() if d==TARGET)
    check(candidates.count(WIRE)==1, "parallel incoming")
    at_tile = locate("x35y29z0")[0]
    ordered = sorted(word)
    for i,(group,tag) in enumerate(SAMPLES):
        body = Path("/"+str(i)+".pnl").read_text()
        suffix = ","+TARGET.replace("_",".")+";"
        check(body.count(ALIAS+suffix)==1, "missing receiver")
        moved = body.replace(ALIAS+suffix,MID+suffix)
        for version in (body,moved):
            net, = [n for n in version.split("\n\tnet ")[1:] if suffix in n]
            nodes = [b.replace(".","_",1) for a,b in edges(net)]
            check([s for s in candidates if s in nodes]==[WIRE] and
                  nodes.count(WIRE)==1 and nodes.count(TARGET)==1, "ambiguous direction")
        check(moved.replace(MID+suffix,ALIAS+suffix)==body, "other edits")
        if not Path("/vendor").exists():
            with Path("/out",tag+".pnl").open("x") as stream:
                stream.write(moved)
            with Path("/out",tag+".adc").open("xb") as stream:
                stream.write(Path("/pins.adc").read_bytes())
            report[tag] = dict(changed_spellings=1)
            continue
        directory = Path("/vendor",tag)
        log = (directory/"td.log").read_text(errors="replace").lower()
        check(json.loads((directory/"sample.json").read_bytes())["steps"][0]["exit_code"]==0 and
              not any(x in log for x in ("warning:","error:")), "reload")
        other = (directory/"td/check.pnl").read_text()
        check(normalize(other)==normalize(moved), "lost spelling")
        reference = parse(Path("/"+str(i)+".bit").read_bytes(),"yadan_monitor")
        actual = parse((directory/"td/design.bit").read_bytes(),"yadan_monitor")
        report[tag] = dict(fields=len(word),changed=len(changes(reference,actual)),
                           correct=all(at(actual,at_tile+p)==v for p,v in word.items()))
        check(reference==actual and report[tag]["correct"], "different encoding")
    if Path("/vendor").exists():
        unique = {tuple(row[p] for p in ordered) for row in codes.values()}
        records = dict(src=WIRE,alias=ALIAS.replace(".","_"),positions=[at_tile+p for p in ordered],
                       writes=[[at_tile+p,word[p]] for p in ordered],codes=sorted(unique))
        with Path("/out/extra.json").open("x") as f:
            json.dump(dict(links={TARGET:records}),f)


if __name__=="__main__":
    if __package__:
        main()
    else:
        report = {}
        try:
            scan(report)
        finally:
            print(json.dumps(report,indent=2))
