"""Cumulative checks of separately calibrated serial observation deliveries."""
from pathlib import Path
import json
import sys

from frames import check,parse
from readback import reject
from serial_audit import declarations, emitted, fixed, load, placement, read, tally


def settings(model):
    result = {}
    for owner in model["sites"]+model["switches"]:
        current = fixed(owner)
        check(result.keys().isdisjoint(current),"overlapping declaration")
        result.update(current)
    for group in model.get("groups",[]):
        for w in group["members"][1:]:
            p = w["bit"]
            check(p not in result,"peripheral overlap")
            result[p]=w["value"]
    return result


def increment(before, after, parts, peripheral=None):
    old = {s["to"]:s for s in before["switches"]}
    new = {s["to"]:s for s in after["switches"]}
    base = before if not peripheral else peripheral[0]
    check(old.keys()==new.keys() and base|{"switches":[]}==after|{"switches":[]}, "graph changed")
    expected = {k:fixed(v) for k,v in old.items()}
    registered = set()
    for packet in parts:
        for key,sheet in packet.get("upgrades",{}).items():
            row = dict(sheet["writes"])
            check(key not in registered and sheet["src"]==old[key]["from"] and
                  expected[key].items()<row.items(), "invalid upgrade")
            check(sheet["codes"].count([row[p] for p in sheet["positions"]])==1,"nonunique upgrade")
            expected[key]=row
            registered.add(key)
        for key,pairs in packet.get("exits",{}).items():
            check(key not in registered and old[key].get("claims") and len(expected[key])==16
                  and expected[key].keys().isdisjoint(dict(pairs)), "not a new pass exit")
            expected[key].update(pairs)
            registered.add(key)
    if peripheral:
        for key,writes in peripheral[1].items():
            check(key not in registered and expected[key].keys().isdisjoint(dict(writes)), "trunk collision")
            registered.add(key)
            expected[key].update(writes)
    for key,edge in new.items():
        check(edge|{"writes":[]}==old[key]|{"writes":[]}, "physical route changed")
        check(fixed(edge)==expected[key], "wrong or omitted setting")
    return len(registered)


def main(report):
    rows = read("ledger")["rows"]
    placement(rows)
    old = declarations(rows,report)
    complete = Path("/subject.bit").read_bytes()
    reference = parse(complete,"yadan_monitor")
    body = complete.partition(b"\n\n")[2]
    pos = 0
    for _ in range(12):
        pos += 2+int.from_bytes(body[pos:pos+2],"big")//8
    ec = body[pos:pos+624470]
    report.update(revision=sys.argv[1],versions={},timing="not_verified",board="not_run")
    shared = read("shared")
    check(len(shared)==1,"shared control")
    for bit,wire in shared.items():
        writers = [s for s in old["switches"] if int(bit) in fixed(s)]
        check(len(writers)==1 and writers[0]["to"]==wire and fixed(writers[0])[int(bit)]==0,"SR request")
    original,_,_,prior = emitted(old,"base",rows)
    check(original==settings(old),"original scope")
    for number in (8,9,10,11):
        if not Path(f"/model-{number}.toml").is_file():
            break
        current = load(f"model-{number}")
        prefix=f"r{number}/"
        check(Path("/",prefix,"revision.txt").read_text().strip()==sys.argv[1],"producer")
        packets = {8:("exits","MI"), 9:("expanded",), 10:("ordinary",), 11:()}[number]
        parts = [read(n) for n in packets]
        peripheral = perimeter(old, current, rows, report) if number == 10 else None
        if number == 11:
            peripheral = pad_clock(old,rows,report)
        changed = increment(old,current,parts,peripheral)
        declared = settings(current)
        previous = settings(old)
        check(previous.items()<=declared.items(),"previous write lost")
        extra = {p:v for p,v in declared.items() if p not in previous}
        detail = report["versions"][number] = dict(switches=changed, added=len(extra),high=sum(extra.values()),
                                                    shared_zero=len(shared), cases={})
        errors = []
        for case in ("base","prune","restore"):
            written,raw,image,visits = emitted(current,case,rows,prefix)
            old_writes,_,_,old_usage = emitted(old,case,rows,"" if number==8 else f"r{number-1}/")
            check(visits==old_usage and old_writes.items()<=written.items(),"changed path or state")
            entry = detail["cases"][case] = tally(written,raw,image,reference,ec,complete)
            entry.update(requests=sum(visits.values()),shared=sum(v>1 for v in visits.values()))
            if case=="base":
                check(written==declared and visits==prior,"current active inventory")
                first = raw
                if number == 11:
                    report["full"] = final_record(current, written, image, reference, raw, ec, complete)
                for edge in current["switches"]:
                    for w in list(edge["writes"]):
                        if w["bit"] in extra:
                            edge["writes"].remove(w)
                            reject("wrong or omitted setting",increment,old,current,parts,peripheral)
                            errors.append(1)
                            edge["writes"].append(w)
                increment(old,current,parts,peripheral)
            if case=="restore":
                check(first==raw,"changed restoration")
        detail["omissions_rejected"]=len(errors)
        old = current
    report["restored"]=True


def perimeter(old,current,rows,report):
    packet=read("peripheral")
    clocks=[r for r in rows if r["kind"]=="clock"]
    roots={r["root"] for r in clocks}
    check(len(roots)==1 and len(clocks)==47,"clock count")
    clock, = [s for s in old["sites"] if s["pins"]["p"] in roots]
    trigger = clock["name"]
    anchor = dict(site=trigger,**clock["writes"][0])
    shared = set.intersection(*({s["dst"] for s in row["steps"]} for row in clocks))
    check(packet["clock"].keys()<=shared and sum(map(len,packet["clock"].values()))==2,"clock trunk")
    group = dict(name="serial_board",triggers=[trigger],members=[anchor])
    for name,count,level in (("device",2,1),("unused",124,0)):
        check(len(packet[name])==count and all(v==level for _,v in packet[name]),"peripheral code")
        group["members"].extend(dict(resource=name,bit=p,value=bool(v)) for p,v in packet[name])
    preset=sorted(p for p,v in packet["unused"])
    base = old|dict(groups=[group],ones=preset,requires=old["requires"]+["groups"],
                    resources=old["resources"]+["device","unused"])
    def complete(model):
        check(model["groups"]==[group] and model["ones"]==preset, "wrong trigger or fields")
    complete(current)
    rejected=[reject("wrong trigger or fields",complete,current|{"groups":[group|{"triggers":["other"]}]}),
              reject("wrong trigger or fields",complete,current|{"ones":preset+[0]})]
    for i in range(1,len(group["members"])):
        members=group["members"][:i]+group["members"][i+1:]
        reject("wrong trigger or fields",complete,current|{"groups":[group|dict(members=members)]})
    complete(current)
    report["peripheral"] = dict(clock_users=len(clocks),clock_fields=2,device_fields=2,unused=124,
                               shared_trigger=1, rejected=rejected, rejected_omissions=126)
    return base,packet["clock"]


def pad_clock(prior,rows,report):
    word=read("pad-clock")["clock"]
    target, = word
    paths=[r for r in rows if any(step["dst"]==target for step in r["steps"])]
    row,=paths
    check(row["kind"]=="clock" and ".osclk" in row["id"] and len(word[target])==1 and
          word[target][0][1]==1,"output clock user")
    before={s["to"]:s for s in prior["switches"]}
    arcs=[s["dst"] for s in row["steps"]]
    location=arcs.index(target)
    check(0<location<len(arcs)-1 and not before[target]["writes"],"pre-existing switch")
    incoming=arcs[location+1]
    outgoing=arcs[location-1]

    def connected(arcs):
        check(target in arcs and arcs[target]["from"]==incoming and arcs[outgoing]["from"]==target,
              "missing clock conductor")
    connected(before)
    failure=reject("missing clock conductor",connected,{k:v for k,v in before.items() if k!=target})
    connected(before)
    report["output_clock"]=dict(users=len(paths), new_level=1,rejected=failure)
    return prior,word


def final_record(model, written, image, reference, raw, ec, complete):
    check(all(s["writes"] or not s.get("claims") for s in model["switches"]),"missing pass")
    check(raw==ec and image==reference,"not an exact EC region")
    select=bytearray(1259*488)
    for p in written:
        select[p//8] |= 128>>(p%8)
    covered=int.from_bytes(select,"big")
    unknown = 1259*488*8-len(written)
    target = int.from_bytes(b"".join(reference),"big")
    check(covered.bit_count()==len(written) and not target & ~covered,"unexplained high")
    check(unknown==1259*488*8-covered.bit_count(),"bit budget")
    labels=read("layouts")
    check(len(labels)==len(set(labels))==233 and "yadan_monitor/timing-23" not in labels,"layout identity")
    elsewhere=0
    for i in range(len(labels)):
        payload=Path("/history",str(i)).read_bytes()
        check(len(payload)==1259*488,"history size")
        elsewhere|=int.from_bytes(payload,"big")
    variable=(elsewhere & ~covered).bit_count()
    unknown_bit = next(p for p in range(1259*488*8) if p not in written)
    def valid(levels):
        check(levels==written,"unapproved write")
    failed=[reject("unapproved write",valid,written|{unknown_bit:v}) for v in (0,1)]
    valid(settings(model))
    check(complete!=raw and len(complete)==629641 and len(raw)==624470, "transmission boundary")
    return dict(active=len(written),unexplained_zero=unknown, also_high_in_history=variable,
                never_high_in_history=unknown-variable,records=1259,ec_bytes=len(ec),
                transfer_bytes=len(complete),payload_equal=True,transfer_equal=False,rejected=failed)


if __name__=="__main__":
    result = {}
    try:
        main(result)
    finally:
        print(json.dumps(result,indent=2))
