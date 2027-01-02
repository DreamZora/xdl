"""Check the transfer against the measured codes before reading actual placement and routing."""
from copy import deepcopy
import json
from pathlib import Path

from decode import decode
if Path("/extras").is_dir():
    from integrate import decode
from fanout import flip
from frames import check, parse, crc16
from pins import at, changes
from projection import frames
from readback import reject
from tiles import split


def actual(folder, plan, ports, drivers, decoded):
    report = json.loads((folder/"report.json").read_bytes())
    table = report["device_bindings"]
    cells = json.loads((folder/"circuit.json").read_bytes())["cells"]
    layout = json.loads((folder/"layout.json").read_bytes())
    check(report["implementation"]=="native" and report["board"]=="not_run" and
          report["timing"]=="not_verified","unmeasured conditions")
    outputs, inputs = {}, {}
    for cell,site in zip(cells,layout["sites"],strict=True):
        place = table["sites"][site]
        wire = place["pins"]["p"]
        x,y,_ = split(wire)
        check((x,y)==(place["x"],place["y"]), "electrode")
        if wire==plan.get("constant",{}).get("root"):
            item = plan["constant"]
            check(cell["kind"]=="truth:"+str(item["value"]) and wire not in inputs,"constant source")
            check({s["bit"]:int(s["value"]) for s in place["writes"]}==dict(item["writes"]),
                  "constant writes")
            inputs[wire] = cell["outputs"]["O"]
            continue
        if wire.endswith("_hard_gnd"):
            check(cell["kind"]=="truth:0" and wire not in inputs,"ground source")
            inputs[wire] = cell["outputs"]["O"]
            continue
        check(place["pad"]==ports[wire]==cell["name"], "electrode")
        if wire in drivers:
            check(wire not in inputs and cell["kind"]=="input","source")
            inputs[wire] = cell["outputs"]["O"]
        else:
            check(wire not in outputs and cell["kind"]=="output","destination")
            outputs[wire] = cell["inputs"]["I"]
    check(outputs.keys()==plan["paths"].keys() and inputs.keys()==set(drivers) and
          len(set(inputs.values()))==len(inputs),"endpoint inventory")
    wires = table["wires"]
    graph = {(s["from"],s["index"]):s for s in table["switches"]}
    routes = {}
    for key,items in layout["routes"].items():
        for src,index in items:
            edge = graph[src,index]
            dst = wires[edge["to"]]
            check(dst not in routes and not edge["invert"],"duplicate or inverted assignment")
            if dst in plan["passes"]:
                pool = "pass_"+dst
                check(table["pools"][pool]==1 and edge["claims"]=={pool:1},"feedthrough capacity")
            routes[dst] = wires[src],int(key)
    check(routes.keys()==decoded.keys(),"wrong branch set")
    for terminal,trail in plan["paths"].items():
        net = inputs[plan["target"][terminal][2]]
        check(outputs[terminal]==net,"wrong root")
        for dst in trail:
            check(routes[dst]==(decoded[dst], net),"wrong branch")
    return report["data_sha256"]


def controls(plan, raw, evidence, dropped):
    image = frames(raw)
    source, field = plan["active"][dropped]
    fake = deepcopy(plan)
    fake["choices"][dropped]["unrelated"] = field
    errors = [reject("unrecognized or duplicate selector",decode,fake,image,evidence)]
    profiles,locate,links,proofs,boundary = evidence
    parallel = links | {dropped:links[dropped]+[source]}
    errors.append(reject("insufficient evidence",decode,plan,image,(profiles,locate,parallel,proofs,boundary)))
    fake = deepcopy(plan)
    fake["target"][dropped] = "wrong","wrong","other",None
    errors.append(reject("wrong electrode",decode,fake,image,evidence))
    errors.append(reject("unrecognized or duplicate selector",decode,plan,flip(raw,next(iter(field))),evidence))
    borrowed = plan["passes"].keys() & plan["active"].keys()
    for dst in borrowed:
        p = next(iter(plan["active"][dst][1]))
        reject("pass truth",decode,plan,flip(raw,p),evidence)
    proven = plan["active"].keys() & proofs.keys()
    for dst in proven:
        missing = proofs.copy()
        del missing[dst]
        reject("insufficient evidence",decode,plan,image,(profiles,locate,links,missing,boundary))
        duplicate = links | {dst:links[dst]+[plan["active"][dst][0]]}
        reject("insufficient evidence",decode,plan,image,(profiles,locate,duplicate,proofs,boundary))
    if proven:
        rev = {k:list(reversed(v)) for k,v in links.items()}
        check(decode(plan,image,evidence)==decode(plan,image,(profiles,locate,rev,proofs,boundary)),
              "branch ordering")
    check(decode(plan,frames(raw),evidence)==decode(plan,image,evidence),"recovery")
    return dict(rejected=errors,borrowed_faults=len(borrowed),removed_proofs=len(proven),duplicate_arcs=len(proven))


def prune(plan, dropped):
    trimmed = deepcopy(plan)
    del trimmed["paths"][dropped]
    used = {n for path in trimmed["paths"].values() for n in path}
    pruned = trimmed["active"].keys() - used
    check(pruned and set(plan["paths"][dropped]) & used,"no shared path")
    for node in pruned:
        del trimmed["active"][node]
    return trimmed, {p:v for node in pruned for p,v in plan["active"][node][1].items()}


def records(root):
    table = json.loads((root/"report.json").read_bytes())["device_bindings"]
    raw = (root/"image.bit").read_bytes()
    image = frames(raw)
    wires = table["wires"]
    selectors = {(s["from"], s["index"]):s for s in table["switches"]}
    layout = json.loads((root/"layout.json").read_bytes())
    active = {}
    values = {}
    def confirm(item):
        for setting in item["writes"]:
            p, v = setting["bit"], int(setting["value"])
            check(at(image,p)==v and values.setdefault(p,v)==v, "inconsistent commitment")
    for idx in layout["sites"]:
        confirm(table["sites"][idx])
    triggers = {table["sites"][idx]["name"] for idx in layout["sites"]}
    for group in table.get("groups",[]):
        if triggers.intersection(group["triggers"]):
            confirm(dict(writes=group["members"]))
    for group in layout["routes"].values():
        for src,idx in group:
            step = selectors[src,idx]
            dst = wires[step["to"]]
            check(dst not in active,"repeated destination")
            active[dst] = wires[src]
            confirm(step)
    return active,values,image


def prior(folder,locate):
    before,old,reference = records(Path("/previous",folder.parent.name,"delivery"))
    routes,current,image = records(folder)
    check(before.items() <= routes.items(), "changed physical route")
    excluded = old.keys()-current.keys()
    if excluded:
        check(Path("/site-controls.json").exists() and len(excluded)==18 and all(old[p]==0 for p in excluded),
              "lost prior bit")
        controls = json.loads(Path("/site-controls.json").read_bytes())
        offsets = {p for group in controls.values() for options in group.values()
                   for choice in options.values() for p,_ in choice}
        previous = json.loads(Path("/previous",folder.parent.name,"delivery/report.json").read_bytes())
        table = previous["device_bindings"]
        removed = set()
        for s in table["switches"]:
            x,y,name = split(table["wires"][s["to"]])
            if name=="e5":
                base = locate(f"x{x}y{y}z0")[0]
                removed.update(w["bit"] for w in s["writes"] if w["bit"]-base in offsets)
        check(removed==excluded and len(offsets)==24,"unrelated mode exclusion")
    check(all(current.get(p)==v for p,v in old.items() if p not in excluded), "changed prior bit")
    extra = current.keys()-old.keys()
    check(changes(image,reference)=={p for p in extra if current[p]}, "extra frame difference")
    return dict(retained=len(before), previously_checked=len(old), excluded=len(excluded), additional=len(extra),
                ones=sum(current[p] for p in extra))


def peripheral(model,folder,ports,raw,reference):
    controls = model["peripheral"]
    graph = json.loads((folder/"report.json").read_bytes())["device_bindings"]
    trigger = ports[controls["trigger"]]
    group, = graph["groups"]
    check(group["triggers"]==[trigger],"changed peripheral trigger")
    selected, = [s for s in graph["sites"] if s["name"]==trigger]
    placement = json.loads((folder/"layout.json").read_bytes())["sites"]
    check(selected["name"] in {graph["sites"][i]["name"] for i in placement},"inactive group")
    committed = {w["bit"]:int(w["value"]) for w in group["members"]}
    expected = controls["device"] | controls["unused"]
    check(expected.items()<=committed.items(),"missing applied controls")
    def members(entries):
        for owner in ("device","unused"):
            actual = {entry["bit"]:int(entry["value"]) for entry in entries if entry.get("resource")==owner}
            check(actual==controls[owner],"missing resource control")
    members(group["members"])
    rejected = 0
    for m in group["members"]:
        if m.get("resource")=="unused":
            reject("missing resource control",members,[v for v in group["members"] if v != m])
            reject("peripheral setting",check_level,corrupt_record(raw,m["bit"]),m["bit"],0)
            rejected+=1
    check(rejected==len(controls["unused"])==124,"inactive extent")
    for wire, fields in controls["clock"].items():
        row, = [e for e in graph["switches"] if graph["wires"][e["to"]]==wire]
        check(fields.items()<={v["bit"]:int(v["value"]) for v in row["writes"]}.items(),"trunk assignment")
    if Path("/contact.json").exists():
        additional = json.loads(Path("/contact.json").read_bytes())["clock"]
        for wire, fields in additional.items():
            for p,v in fields:
                reject("peripheral setting",check_level,corrupt_record(raw,p),p,v)
    image = frames(raw)
    return dict(explicit_resets=rejected, member_omissions=rejected, corruption=rejected,
                missing=sum((int.from_bytes(a,"big") & ~int.from_bytes(b,"big")).bit_count()
                    for a,b in zip(reference,image,strict=True)),
                excess=sum((int.from_bytes(b,"big") & ~int.from_bytes(a,"big")).bit_count()
                    for a,b in zip(reference,image,strict=True)))


def check_level(image,bit,level):
    check(at(image,bit)==level,"peripheral setting")


def corrupt_record(raw, p):
    # The full input was already checked. Each single-bit edit changes only
    # this frame and its own checksum; all other validated records are reused.
    number,bit = divmod(p,3904)
    start = 6+number*496
    packet = bytearray(raw[start:start+496])
    packet[2+bit//8] ^= 128>>(bit%8)
    prefix = raw[2:6] if number==0 else b""
    packet[490:492] = crc16(prefix+packet[2:490]).to_bytes(2,"big")
    check(crc16(prefix+packet[2:490])==int.from_bytes(packet[490:492],"big"),"edited frame CRC")
    return {number:packet[2:490]}


def explicit_sites(model, folder, raw, evidence):
    """A blank frame cannot tell whether a zero was intentional."""
    previous = Path("/previous",folder.parent.name,"delivery")
    def read(directory):
        graph = json.loads((directory/"report.json").read_bytes())["device_bindings"]
        owners = {}
        for site in graph["sites"]:
            for entry in site["writes"]:
                p = entry["bit"]
                check(p not in owners,"multiple site owners")
                owners[p] = (site["pins"]["p"],int(entry["value"]))
        return owners

    old = read(previous)
    table = read(folder)
    expected = {p:(src,v) for role in ("sites","pads") for src,bits in model[role].items()
                for p,v in bits.items()}
    def validate(owners):
        check(owners==expected,"missing explicit control")
    validate(table)
    check(old.items() < table.items(),"prior site coverage")
    reject("missing explicit control",validate,old)
    additions = table.keys()-old.keys()
    zeros = 0
    def check_bit(image,p,level):
        check(at(image,p)==level,"wrong site value")
    for p in additions:
        saved = table.pop(p)
        reject("missing explicit control",validate,table)
        table[p] = saved
        reject("wrong site value",check_bit,corrupt_record(raw,p),p,saved[1])
        zeros += int(not saved[1])
    validate(table)
    result = dict(additional=len(additions), explicit_zeros=zeros, older_rejected=True,
                missing_rejected=len(additions), corrupt_rejected=len(additions),
                same_bytes=raw==(previous/"image.bit").read_bytes())
    if Path("/shared.json").exists():
        shared = json.loads(Path("/shared.json").read_bytes())
        check(len(shared)==1,"shared contacts")
        (addr,dst), = shared.items()
        p = int(addr)
        check(p not in table and model["active"][dst][1][p]==0,"not a single explicit zero")
        receipt = json.loads((folder/"report.json").read_bytes())["device_bindings"]
        matches = [(receipt["wires"][s["to"]],int(w["value"])) for s in receipt["switches"]
                   for w in s["writes"] if w["bit"]==p]
        check(matches==[(dst,0)],"wrong zero owner")
        ref = deepcopy(model)
        del ref["choices"][dst][model["active"][dst][0]][p]
        reason = "extra code" if dst in model["extras"] else "insufficient evidence"
        reject(reason,decode,ref,frames(raw),evidence)
        reject("unrecognized or duplicate selector",decode,model,flip(raw,p),evidence)
        result["shared_zero"]=dict(owners=1, omitted_rejected=True, corrupt_rejected=True)
    return result


def verify(stats, plan, evidence, binding, dropped):
    native = Path("/native")
    drivers,ports = binding
    check(json.loads((native/"status.json").read_bytes())==
          dict(base="delivered",cut="E_IMPLEMENT",prune="delivered",restore="delivered"), "outcomes")
    reference = parse(Path("/serial.bit").read_bytes(),"yadan_monitor")
    if "constant" in plan:
        variant = parse(Path("/variant.bit").read_bytes(),"yadan_monitor")
        extra = plan["constant"]
        fields = dict(extra["writes"])
        for ref in extra["links"].values():
            fields.update(ref["writes"])
        difference = changes(variant,reference)
        stats["variant"]["changed"] = len(difference)
        stats["variant"]["outside"] = len(difference-fields.keys())
        check(difference <= fields.keys(),"unexplained vendor changes")
        check(all(at(variant,p)==v for p,v in fields.items()),"variant placement")
        reference = variant
    stats.update(revision=(native/"revision.txt").read_text().strip(),board="not_run",timing="not_verified",
                 frames=len(reference),cases={})
    check(len(reference)==1259,"frame count")
    pruned, removed = prune(plan,dropped)
    for name,model in (("base",plan),("prune",pruned),("restore",plan)):
        folder = native/name/"delivery"
        raw = (folder/"image.bit").read_bytes()
        image = frames(raw)
        links,values = decode(model,image,evidence)
        wrong = sum(at(reference,p)!=v for p,v in values.items())
        row = stats["cases"][name] = dict(switches=len(links),terminals=len(model["paths"]),
                                         nets=len(drivers),bits=len(values),wrong=wrong)
        check(not wrong and decode(model,reference,evidence)==(links,values),"vendor values")
        check(sum(int.from_bytes(group,"big").bit_count() for group in image)==sum(values.values()),
              "out of scope write")
        identity = actual(folder,model,ports,drivers,links)
        if Path("/previous").exists():
            row["prior"] = prior(folder,evidence[1])
        if Path("/explicit").exists():
            row["commitments"] = explicit_sites(model,folder,raw,evidence)
        if "peripheral" in model:
            row["peripheral"] = peripheral(model,folder,ports,raw,reference)
            if Path("/contact.json").exists():
                expected = {p for p,v in removed.items() if v} if name=="prune" else set()
                check(changes(reference,image)==expected,"unexpected frame residue")
                row["frame_differences"] = len(expected)
        if name=="base":
            initial, baseline, key = raw,image,identity
            stats["faults"] = controls(model,raw,evidence,dropped)
            inverted = links.copy()
            inverted[dropped] = "other"
            reject("wrong branch",actual,folder,model,ports,drivers,inverted)
            stats["faults"]["rejected"].append("wrong branch")
            if "extras" in plan:
                from integrate import faults
                stats["extension_faults"] = faults(plan,raw,evidence)
        if name=="prune":
            check(not any(at(image,p) for p in removed), "discarded branch")
            check(changes(image,baseline)=={p for p,v in removed.items() if v}, "incorrect branch diff")
            row.update(removed=len(removed), changed=sum(removed.values()))
        if name=="restore":
            check(raw==initial, "unrestored bytes")
        check(key==identity,"different compiled graph")
    stats["restored"] = True
