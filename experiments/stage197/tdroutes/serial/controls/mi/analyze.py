"""Check the MI input from physical cell reports, explicit fixtures and independent frame deltas."""
from collections import Counter, defaultdict
from pathlib import Path
import json
import re

import gaps
from fit import fields, geometry, bits
from frames import check, parse
from mutate import TRIALS, edit, identity
from pins import at, changes
from read_sr import reload
import read_sr
from readback import payload, reject
from same import body
from project import predecessor


def truth(block, port, lane):
    value, = re.findall(r"^\s*\."+port+r"\(\{([^}]+)\}\)",block,re.M)
    return value.split(",")[1-lane].strip()


def module(text, instance):
    cell, = [part.split(");",1)[0] for part in text.split("  EG_PHY_MSLICE #(")[1:]
             if re.search(r"^\s*\\?"+re.escape(instance)+r"\s+\(",part.split(");",1)[0],re.M)]
    check('.REG0_SD("MI")' in cell,"data mux")
    return cell


def connection(text, cell, source):
    check(truth(module(text,cell),"mi",0)==source,"MI source")


def probe(instance, log, tag, source):
    block = log.split("Inst      : "+instance+" ")[1].split("Inst      : ")[0]
    x,y = re.fullmatch(r"x(\d+)y(\d+)",tag).groups()
    check(f"col={x} row={y}" in block and re.search(r"Offset\s+\|\s+1\n",block)
          and re.search(r"\|\s+mi\[0\]\s+\|[^|]*\|\s+"+re.escape(source)+r"\s*\n",block),"placed source")
    return block


def fixture(locate, reference, positions, sd):
    tie = None
    stats = Counter()
    for site in sorted(Path("/sites").iterdir()):
        x,y,z = re.fullmatch(r"x(\d+)y(\d+)z(\d)",site.name).groups()
        tag = f"x{x}y{y}"
        base = locate(tag+"z0")[0]
        pictures = {}
        plans = {}
        values = {}
        for case, source in (("one","1'b1"),("zero","1'b0"),("signal","a_dup_1"),("restore","1'b1")):
            path = site/case
            work = path/"td"
            log = (path/"td.log").read_text(errors="replace")
            check(json.loads((path/"sample.json").read_bytes())["steps"][0]["exit_code"]==0
                  and not re.search("ERROR:",log,re.I),"direct probe")
            warnings = [line for line in log.splitlines() if "WARNING:" in line]
            check(all('Port "a"' in item for item in warnings),"fixture warning")
            stats["unused_a_warnings"] += len(warnings)
            pin = {"1'b1":"_al_n1","1'b0":"_al_n0"}.get(source,source)
            probe("element",log,tag,pin)
            for step in ("gate","route"):
                verilog = (work/(step+".v")).read_text()
                connection(verilog,"element",source)
                check(truth(module(verilog,"element"),"q",0)=="y_dup_1","probe output")
            pnl = body((work/"design.pnl").read_text())
            pictures[case] = payload((work/"design.bit").read_bytes())
            plans[case] = pnl
            values[case] = [at(pictures[case],base+p) for p in positions]
            check([at(pictures[case],base+d) for d in sd]==[0,0],"fixture data selection")
            check((tag+".slice[1].mi[0]" in pnl)==(case in ("zero","signal")), "MI visible")
        lines = [f"element, mi[0], [{x},{y}] ;",f"{tag}.mi2,{tag}.slice[1].mi[0];",f"{tag}.gnd,{tag}.mi2;"]
        check(all(plans["zero"].count(line)==1 for line in lines) and
              [s for s in plans["zero"].splitlines() if s.strip() not in lines]==plans["one"].splitlines(),
              "unrelated route change")
        check(plans["one"]==plans["restore"] and pictures["one"]==pictures["restore"],"fixture restore")
        delta = {p-base for p in changes(pictures["one"],pictures["zero"])}
        check(len(delta)==2 and all(at(pictures["zero"],base+p) for p in delta), "ground delta")
        if tie is not None:
            check(tie==delta,"ground displacement")
        tie = delta
        check(values["zero"]==reference and not any(values["one"]) and any(values["signal"]) and
              values["signal"]!=reference,"tie separation")
        stats["sites"] += 1
    check(stats["sites"]==3,"site count")
    return tie,stats


def original():
    td = Path("/target")
    before = Path("/original/td")
    log = (td/"td.log").read_text(errors="replace")
    previous = Path("/original/td.log").read_text(errors="replace")
    warnings = lambda text:Counter(line for line in text.splitlines() if "WARNING:" in line)
    check("ERROR:" not in log and warnings(log)==warnings(previous),"original diagnostics")
    image = (td/"td/design.bit").read_bytes()
    first = (before/"design.bit").read_bytes()
    measured = parse(image,"yadan_monitor")
    check(measured==parse(first,"yadan_monitor") and first.split(b"\n\n",1)[1]==image.split(b"\n\n",1)[1],
          "changed transfer")
    pnl = (td/"td/design.pnl").read_text().split("Pnl Version:",1)[1]
    check(pnl==(before/"design.pnl").read_text().split("Pnl Version:",1)[1]
          and "x35y23.slice[1].mi[0]" not in pnl and "x35y23.slice[1].q[0],x35y23.q2;" in pnl,
          "original netlist")
    instance = "elapsed_reg[7]_syn_4"
    v = (td/"td/route.v").read_text()
    connection(v,instance,"1'b1")
    cell = module(v,instance)
    check(truth(cell,"q",0)=="primed" and truth(cell,"mi",1).startswith("open_n"),"wrong MI lane")
    block = probe(instance,log,"x35y23","_al_n1")
    check(re.search(r"\|\s+q\[0\]\s+\|[^|]*\|\s+primed\s*\n",block),"Q source")
    supply = log.split("Net: _al_n1\n")[1].split("Net: ")[0]
    check("_al_const_one.O" in supply and instance+".mi[0]" in supply and
          all(re.search(name+r"\s+\|\s+"+value+r"\s*\n",supply) for name,value in
              dict(Drivers="1",Loads="1",is_const1="True",is_XZ="False",is_const0="False").items()),
          "constant network")
    reject("MI source",connection,v,instance,"1'b0")
    reject("MI source",connection,v,instance,truth(cell,"mi",1))
    loaded = reload("/replay","design",(before/"design.pnl").read_text())
    check(loaded==measured,"PNL reload did not restore frames")
    after = module(Path("/replay/design/td/route.v").read_text(),instance)
    check(".mi(" not in after and truth(after,"q",0)=="primed", "reload still has constant")
    return measured,sum(warnings(log).values())


def inputs(code, dst):
    arcs = []
    with Path("/full.dmp").open() as stream:
        for line in stream:
            label, _, tail = line.partition(":")
            arcs.extend([label]*tail.split().count(dst))
    drivers = {}
    for k,values in code.items():
        wire = predecessor(dst,k)
        check(drivers.setdefault(wire,values)==values,"inconsistent MI aliases")
    check(len(arcs)==len(set(arcs))==len(drivers) and set(arcs)==drivers.keys(), "missing MI predecessor")
    check(len(set(drivers.values()))==len(drivers) and all(any(v) for v in drivers.values()),
          "ambiguous MI code")
    return drivers


def require_original(word, source):
    check(word==source, "changed MI")


def main():
    profiles, locate = gaps.install()
    target, warnings = original()
    history = json.loads(Path("/history.json").read_bytes())
    book = json.loads(Path("/book.json").read_bytes())["registers"]
    sd = book["x35y23z1q0"]["fields"]["SD"]
    base = locate("x35y23z0")[0]
    choice = [p-base for p,v in sd["MI"]]
    check(len(choice)==2 and [at(target,p) for p,v in sd["MI"]]==[0,0],"MI field")
    report = dict(original=dict(pnl="unlisted",verilog="constant_one",reported_source="constant_one",
                                same_warnings=warnings, replay="unconnected",same_frames=len(target)),
                  reset=read_sr.audit(locate,target,book,history))
    grid,blocks,order = geometry(locate, profiles)
    check(len(history["cases"])==233 and "yadan_monitor/timing-23" not in history["cases"],"target leak")
    archive = [Path("/images",str(i)).read_bytes() for i in range(233)]
    observed = defaultdict(list)
    for key,i,_,dst,values in history["rows"]["mi2"]:
        x,y = map(int,re.fullmatch(r"x(\d+)y(\d+)_mi2",dst).groups())
        observed[tuple(key)].append((i,(x,y)))
    added = fields(grid,blocks,order,observed,archive,162)
    positions = sorted(set(history["positions"]["mi2"])|added.keys())
    check(len(positions)==10 and len(added)==1,"MI field extent")
    code = {}
    for src, rows in observed.items():
        for i,xy in rows:
            one = bits(archive[i],grid[xy],positions)
            check(code.setdefault(src,one)==one,"unstable MI2 input")
    ground = list(code[0,0,"gnd"])
    tie,stats = fixture(locate,ground,positions,choice)
    drivers = inputs(code,"x35y23_mi2")
    selected = [at(target,base+p) for p in positions]
    check(not any(selected) and tuple(selected) not in drivers.values(),"unexpected MI source")
    check({p for p,v in zip(positions,ground,strict=True) if v}==tie, "ground mismatch")
    report["fixture"] = stats
    report["selector"] = dict(field=len(positions),data=len(choice),additional=len(added),
                              candidates=len(drivers),aliases=len(code)-len(drivers),
                              target_code="all_zero",inactive_collision=True,
                              image_only_source="unknown")
    # Inactive is the same as one in this projection. Do not expose it as
    # a selectable high driver without the original cell report.
    for k in range(len(selected)):
        wrong = list(selected)
        wrong[k] ^= 1
        reject("changed MI",require_original,wrong,selected)
    for candidate in drivers.values():
        reject("changed MI",require_original,list(candidate),selected)
    require_original([at(target,base+p) for p in positions],selected)
    for trial in TRIALS:
        text = Path("/plans",trial).read_text()
        _,_,tile,_ = identity(text)
        start = locate(tile+"z0")[0]
        registered = parse(Path("/bits",trial).read_bytes(),"yadan_monitor")
        for kind in ("baseline","F","ground","restore"):
            actual = reload("/reloaded",trial+"-"+kind,edit(text,kind))
            diff = {p-start for p in changes(actual,registered)}
            expected = {"F":{choice[0]},"ground":tie}.get(kind,set())
            check(diff==expected and all(at(actual,start+p) for p in diff),"unrelated selector")
            expected_pin = ground if kind=="ground" else selected
            check([at(actual,start+p) for p in positions]==expected_pin,"wrong MI driver")
            if kind!="F":
                v = Path("/reloaded",trial+"-"+kind,"td/route.v").read_text()
                pin = truth(module(v,"observing_reg_syn_4"),"mi",0)
                check(pin=="1'bx" if kind=="ground" else pin.startswith("open_n"),"reload pin")
    report["serial_edits"] = dict(locations=len(TRIALS), ground_bits=len(tie), f_bits=1,
                                  recovery=len(TRIALS), original_choice="open",ground_verilog="X")
    with Path("/out/mi.json").open("x") as f:
        json.dump(dict(instance="x35y23z1q0",source="constant_one",basis="original_implementation",
                       sd=sd["MI"],input=[[base+d,v] for d,v in zip(positions,selected,strict=True)],
                       candidates=drivers,image_only_source="unknown"),f)
    print(json.dumps(report,indent=2))


if __name__=="__main__":
    main()
