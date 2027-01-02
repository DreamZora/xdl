"""Join only verified, same-net paths. Keep the boundary decoder independent of production."""
from copy import deepcopy
import json
from pathlib import Path

from frames import check, parse
from pins import at, changes
from readback import reject
from tiles import split
from trees import edges


def populated(table):
    return {w["bit"] for site in table["sites"]+table["switches"] for w in site["writes"]}


def branch(record):
    return record["src"], dict(record["writes"])


def extend(plan, extra):
    """Attach only the five complete receiver paths. Other extensions may precede this one."""
    taken = {p for _, row in plan["active"].values() for p in row}
    for dst, path in extra["paths"].items():
        check(dst not in plan["paths"] and path[0] == dst, "existing receiver")
        root = plan["target"][dst][2]
        for name, expected in zip(path, [*path[1:],root], strict=True):
            src, values = branch(extra["links"][name])
            check(expected == src, "wrong predecessor")
            if name in plan["active"]:
                check(plan["active"][name] == (src,values), "shared field changed")
                continue
            check(taken.isdisjoint(values), "overlapping field")
            taken.update(values)
            plan["active"][name] = (src, values)
            plan["choices"][name] = {src:values}
        plan["paths"][dst] = path
    return plan


def decode(plan, image, extra):
    """Recover only the newly added links; the preceding decoder owns the original ones."""
    decoded, bits = {}, {}
    for dst, path in extra["paths"].items():
        node = dst
        walked = []
        while node not in plan["signals"]:
            check(node not in walked and node in extra["links"], "driver missing or cycle")
            walked.append(node)
            reference = extra["links"][node]
            values = {p:at(image,p) for p in reference["positions"]}
            check(sum(list(values.values()) == row for row in reference["codes"]) == 1, "unknown selector")
            src, = unique([s for s,row in plan["choices"][node].items() if row == values])
            check(decoded.setdefault(node,src) == src, "changed source")
            bits.update(values)
            node = src
        check(node == plan["target"][dst][2] and walked == path, "changed path")
    check(decoded.keys() == extra["links"].keys(), "missing edge")
    return decoded, bits


def unique(options):
    check(len(options) == 1, "no unique predecessor")
    return options


def hand(profiles, locate, report):
    """The original weak case has three training occurrences but only one distinct column."""
    count = 0
    source = (0, 0, "n2end0")
    name = "n1beg0"
    info = report["hand"] = []
    for design,x in (("runtime-41",3), ("timing-1",2)):
        root = Path("/hand",design)
        text = (root/"design.pnl").read_text()
        image = parse((root/"design.bit").read_bytes(), "hand_blink")
        net, = [edges(n) for n in text.split("\n\tnet ")[1:]
                if (f"x{x}y0.n2end0",f"x{x}y0.n1beg0") in edges(n)]
        check(sum(dst == f"x{x}y1.s2beg0" for _,dst in net) == 1 and
              sum(src == f"x{x}y0.n2end0" for src,_ in net) == 2 and
              sum(src == f"x{x}y1.n1end0" for src,_ in net) == 1, "hand path")
        base = locate(f"x{x}y0z0")[0]
        row = profiles[name][source]
        check(all(at(image,base+p) == value for p,value in row.items()), "hand mismatch")
        count += 1
        info.append(dict(control=design, bits=len(row), wrong=0))
    check(count == 2, "hand controls")


def extra_fields(label, key, rows, old, report):
    # Establish the set of distinct observations on this row only. Do not
    # borrow a y-1 mid-segment name for an entrance that cannot exist at y0.
    first, last = (table[label,key] for table in rows)
    selected = first[1]
    check(first[1] == last[1] and any(selected), "unstable code")
    if label == "n1beg0" and key == (0,0,"n2end0"):
        check(first[0] == "few" and last[0] == "unseen" and
              len(set(first[2]) | set(last[2])) >= 2 and min(first[3],last[3]) >= 2,
              "changed support")
        check(old[key] == old[(0,-1,"n2mid0")], "alias no longer present")
        report["single_column_reviewed"] = True
    else:
        check(first[0] == last[0] == "repeat", "insufficient support")
    codes = {}
    for table in rows:
        for (name,src), (result,values,*_) in table.items():
            if label != name:
                continue
            check(result != "varies" and codes.setdefault(src,values) == values, "changing source")
    check(sum(selected == v for v in codes.values()) == 1, "boundary code alias")
    offsets = sorted(next(iter(old.values())))
    for alias, observed in old.items():
        if alias != key and [observed[p] for p in offsets] == selected:
            check(alias[1] < 0, "plausible interior alias")
    if key in old:
        check([old[key][p] for p in offsets] == selected, "interior conflict")
    return dict(zip(offsets,selected,strict=True)),list(codes.values())


def prepare(report, before, plan, profiles, locate, found, graph):
    import paths
    from model import toml
    hand(profiles, locate, report)
    rows = [{(name,tuple(src)):values for name,src,*values in json.loads(Path("/edge",name+".json").read_bytes())}
            for name in ("training","review")]
    extra = dict(paths={},links={},other={})
    for dst, candidates in sorted(found.items()):
        if not next(row[3] for row in candidates if row[3] != "known").startswith("outside"):
            continue
        check(len(candidates) == 3, "target depth")
        extra["paths"][dst] = [row[0] for row in candidates]
        for node, source, possible, status in candidates:
            src, = unique(possible)
            check(graph[node].count(src) == 1, "parallel driver")
            x,y,label = split(node)
            u,v,alias = split(source)
            key = u-x,v-y,alias
            old = profiles[label]
            if y == 0:
                check(status.startswith("outside-"), "edge label")
                field, codes = extra_fields(label,key,rows,old,report)
            else:
                check(status == "known" and y == 1, "unknown interior")
                field = old[key]
                codes = [[r[p] for p in sorted(field)] for r in old.values()]
            base = locate(f"x{x}y{y}z0")[0]
            values = [[p+base,field[p]] for p in sorted(field)]
            check(any(v for _,v in values), "empty code")
            positions = [p for p,_ in values]
            check(all(0 <= p < 1259*3904 for p in positions), "address")
            extra["links"][node] = dict(src=src, writes=values, codes=codes, positions=positions)
    check(len(extra["paths"]) == 5 and len(extra["links"]) == 15, "boundary scope")
    old = len(plan["active"])
    extend(plan,extra)
    check(len(plan["paths"]) == 78 and len(plan["active"]) == old+15, "retained edges")
    bits = {p for record in extra["links"].values() for p in record["positions"]}
    check(bits.isdisjoint(populated(before)), "site alias")
    report.update(added=len(extra["paths"]), routes=len(plan["paths"]), new_switches=len(extra["links"]),
                  added_bits=len(bits), y0_bits=sum(len(rec["positions"]) for n,rec in extra["links"].items()
                                                  if split(n)[1] == 0))
    with Path("/out/extra.json").open("x") as out:
        json.dump(extra,out)
    paths.emit(before,plan)
    name = min(dst for dst in extra["links"] if split(dst)[1] == 0)
    select, = [e for e in before["switches"] if e["to"] == name]
    pins = json.loads(Path("/before/base.json").read_bytes())
    pins.setdefault("disabled_switches",[]).append(select["name"])
    with Path("/out/disconnect.json").open("x") as out:
        json.dump(pins,out)
    root, = [s for s in before["sites"] if s["name"] == "segment0"]
    first = root["writes"][0]
    select["writes"].append(dict(bit=first["bit"],value=not first["value"]))
    with Path("/out/clash.toml").open("x") as out:
        for k,v in before.items():
            print(k+"="+toml(v),file=out)


def compare(report, before, original, profiles, locate, found, graph):
    import feedback
    import routes
    import logic
    from fanout import flip
    from projection import frames

    extra = json.loads(Path("/extra.json").read_bytes())
    plan = extend(deepcopy(original),extra)
    check(len(plan["paths"]) == 78 and len(plan["active"]) == 200, "changed scope")
    for dst, trail in extra["paths"].items():
        for hop, raw in zip(trail,found[dst], strict=True):
            check(hop == raw[0] and [plan["active"][hop][0]] == raw[2], "evidence differs")
            check(graph[hop].count(raw[2][0]) == 1, "ambiguous physical source")
    fields = json.loads(Path("/fields.json").read_bytes())
    hand, _, _ = feedback.read("hand",locate,fields)
    signature = [c.tables for c in feedback.chain(hand)]
    report.update(cases={}, revision=Path("/native/revision.txt").read_text().strip(),
                  board="not_run",timing="not_verified")
    for name in ("base","all","restore"):
        root = Path("/native",name,"delivery")
        raw = (root/"image.bit").read_bytes()
        image = frames(raw)
        data = parse(Path("/vendor",name,"design.bit").read_bytes(),"yadan_blink")
        text = Path("/vendor",name,"check.pnl").read_text()
        links, values = routes.decode(original,image,profiles,locate)
        check(routes.decode(original,data,profiles,locate)==(links,values), "prior routes")
        added, written = decode(plan,image,extra)
        check(decode(plan,data,extra)==(added,written), "boundary routes")
        check(values.keys().isdisjoint(written) and len(added) == 15, "new field collision")
        observed = populated(before) | values.keys() | written.keys()
        check(len(observed) == 2883+len(written), "overlapping addresses")
        check(all(at(image,p)==at(data,p) for p in observed), "absolute mismatch")
        prior = frames(Path("/prior",name,"delivery/image.bit").read_bytes())
        check(changes(image,prior)=={p for p,v in written.items() if v}, "unexpected change")
        if name == "base":
            baseline, vendor, initial = image, data, raw
            report["faults"] = []
            for node in added:
                if split(node)[1] != 0:
                    continue
                src = added[node]
                positions = extra["links"][node]["positions"]
                other = deepcopy(plan)
                del other["choices"][node][src]
                report["faults"].append(reject("no unique predecessor",decode,other,image,extra))
                bad = deepcopy(plan)
                bad["choices"][node]["other"] = written_at = dict(plan["choices"][node][src])
                report["faults"].append(reject("no unique predecessor",decode,bad,image,extra))
                bit = next(p for p in positions if [v ^ int(q==p) for q,v in written_at.items()]
                           not in extra["links"][node]["codes"])
                report["faults"].append(reject("unknown selector",decode,plan,flip(raw,bit),extra))
            check(decode(plan,image,extra)==(added,written), "route restoration")
        delta = changes(image,baseline)
        check(delta == changes(data,vendor) and len(delta)==(47 if name == "all" else 0), "clock delta")
        if name == "restore":
            check(raw==initial, "restored bytes")
        cells, _ = feedback.project(text,image,locate,fields)
        for lamp in (0,1):
            check(not feedback.replay(cells,"count","xumi$sys$release",signature,lamp), "image states")
        pairs, _, receipt = logic.read(root)
        logic.full(pairs, feedback.chain(cells),0)
        nets = routes.actual(root,receipt,pairs,plan,links | added)
        report["cases"][name] = dict(absolute=len(observed),wrong=0, changed=len(delta), receivers=78,
                                     switches=len(links)+len(added), added=len(written), nets=nets,
                                     added_ones=sum(written.values()), unknown_delays=receipt["unknown_switch_delays"],
                                     image_states=feedback.STATES*2,circuit_states=feedback.STATES*2)
    report["restored"] = True
