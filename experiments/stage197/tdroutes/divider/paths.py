"""Identify observable driver-to-receiver paths using only reports and prior training."""
from collections import defaultdict, Counter
import json
from pathlib import Path
import re
import sys
import tomllib

import conductors
from frames import check
import feedback
import gaps
import learn
from model import toml
from tiles import split, tile
from trees import edges


def inputs(table, text):
    """Match every declared receiving pin to an actual lane, independently of routing."""
    source = {}
    sinks = {}
    cells = feedback.netlist(text)
    declarations = feedback.workloads.parse(text.replace("16'H", "16'h"),
                                            dict(mslices=10, lslices=10), "yadan_blink")
    for cell in cells.values():
        x, y, z = cell.xyz
        if cell.model in ("mslice", "lslice"):
            cell.tables = declarations[f"x{x}y{y}z{z}"][1]
    _, regs = feedback.states(cells, "count", "xumi$sys$release")

    def node(xyz, role, lane):
        x, y, z = xyz
        return f"x{x}y{y}_{role}{2*z+lane}"

    def connect(wire, address, role, lane, *, driver=False):
        label = node(address, role, lane)
        if driver:
            check(label not in source, "two outputs on one conductor")
            source[label] = wire
        else:
            check(label not in sinks, "two terminals at one pin")
            sinks[label] = wire

    for index, (cell, lane, selector) in enumerate(regs[f"count[{i}]"] for i in range(23)):
        connect(f"q{index}", cell.xyz, "q", lane, driver=True)
        if selector == "MI":
            connect((f"x{cell.xyz[0]}y{cell.xyz[1]}z{cell.xyz[2]}q{lane}", "data"), cell.xyz, "mi", lane)
        elif index:
            for letter in "cd":
                connect((f"clear{index}", letter), cell.xyz, letter, lane)
    for name, wire in (("led_dup_3", "lit"), ("xumi$sys$release[0]", "stage"), ("xumi$sys$release[1]", "release")):
        cell, lane, _ = regs[name]
        connect(wire, cell.xyz, "q", lane, driver=True)
    cell, lane, _ = regs["xumi$sys$release[1]"]
    connect((f"x{cell.xyz[0]}y{cell.xyz[1]}z{cell.xyz[2]}q{lane}", "data"), cell.xyz, "mi", lane)
    for label, z, lane in [("nibble",0,0), ("ten",1,0), ("middle",2,0), ("bottom",3,0),
                           ("upper",2,0), ("eighteen",2,1), ("terminal",3,1),
                           ("invert",2,0), ("toggle",0,0)]:
        site, = [s for s in table["sites"] if s["name"] == label]
        xyz = site["x"], site["y"], z
        if label != "toggle":
            connect(site["pins"]["result"], xyz, "f", lane, driver=True)
        for letter in table["modes"][label]["inputs"]:
            connect((label, letter), xyz, letter, lane)
    for index, block in enumerate(feedback.chain(cells)):
        name = f"segment{index}"
        site, = [s for s in table["sites"] if s["name"] == name]
        for pos in range(0 if index else 1, 4):
            i = pos if index else pos-1
            connect((name, "data"+str(i)), block.xyz, "ab"[pos%2], pos//2)
            if index or i:
                connect(site["pins"]["sum"+str(i)], block.xyz, ("f", "fx")[pos%2], pos//2, driver=True)
    return source, sinks


def passes(nets, locate, incoming, reserved):
    """Read lane assignments only. Derive row contents from the selected input."""
    offsets = json.loads(Path("/fields.json").read_bytes())
    result = {}
    occupied = set(reserved)
    for net in nets:
        for listing in re.findall(r"feedthroughs\s*\{([^}]*)\}", net):
            for item in listing.strip().splitlines():
                name, z, pin, lane, output = re.fullmatch(
                    r"(x\d+y\d+)_([0-3])\(([abcd])([01])\.(fx?)\4\)", item.strip()).groups()
                n = str(2*int(z)+int(lane))
                src = name+"_"+pin+n
                dst = name+"_"+output+n
                check((src.replace("_","."), dst.replace("_",".")) in edges(net), "pass not on net")
                check(src not in incoming[dst] and dst not in result, "double occurrence of pass")
                key = ("F" if output == "f" else "G")+lane
                if key == "F0" and int(z) < 2:
                    addresses = locate(name+"z"+z)
                else:
                    shift = locate(name+"z0")[0]-locate("x1y56z0")[0]
                    addresses = [p+shift for p in offsets[f"z{z}_{key}"]]
                check(len(set(addresses)) == 16 and occupied.isdisjoint(addresses), "pass alias")
                occupied.update(addresses)
                axis = "abcd".index(pin)
                result[dst] = (src, {p:(row>>axis)&1 for row,p in enumerate(addresses)})
    check(len(result) == 13, "pass declarations")
    return result


def exits(incoming, nodes):
    """Learn only unambiguous matches of a local exit and a physical conductor."""
    observations = defaultdict(set)
    plans = sorted(Path("/plans").glob("*/*"))
    check(len(plans) == 54, "prior layouts")
    for plan in plans:
        for net in plan.read_text().split("\n\tnet ")[1:]:
            pairs = [(a.replace(".","_",1),b.replace(".","_",1)) for a,b in edges(net)]
            seen = {b for _,b in pairs}
            for src, dst in pairs:
                if src in nodes:
                    continue
                options = conductors.possible(src, seen, nodes, incoming[dst])
                if len(options) == 1:
                    x,y,_ = split(dst)
                    a,b,label = split(src)
                    u,v,wire = split(options[0])
                    observations[a-x,b-y,label].add((u-x,v-y,wire))
    return observations


def analyze(table, text, profiles, locate, bridge=False):
    outputs, pins = inputs(table, text)
    # Keep each actual driver and the physical pin on the same PNL net.
    stats = Counter()
    paths = {}
    targets = {}
    blocks = text.split("\n\tnet ")[1:]
    nets = [edges(net) for net in blocks]
    wanted = {dst.replace(".", "_", 1) for net in nets for _, dst in net}
    if bridge:
        for plan in Path("/plans").glob("*/*"):
            wanted.update(b.replace(".", "_", 1) for _, b in edges(plan.read_text()))
    incoming = defaultdict(list)
    nodes = set()
    with Path("/full.dmp").open() as stream:
        for line in stream:
            src, sep, tail = line.partition(":")
            if src.startswith("x") and sep:
                nodes.add(src)
                for dst in tail.split():
                    if dst in wanted:
                        incoming[dst].append(src)
    check(len(nodes) == 649774, "graph size")
    protected = {w["bit"] for s in table["sites"]+table["switches"] for w in s["writes"]}
    check(len(protected) == 936, "original fields")
    borrowed = passes(blocks, locate, incoming, protected) if bridge else {}
    aliases = exits(incoming, nodes) if bridge else {}
    pass_uses = 0
    resolved = 0
    records = {}
    counts = Counter()
    for net in nets:
        for a,b in net:
            if ".slice[" not in b and ".pad[" not in b:
                continue
            if a.replace(".", "_", 1) in pins and ".slice[" in b:
                kind = "eligible"
            elif ".pad[" in b:
                kind = "pad"
            elif b.endswith(".clk"):
                kind = "clock"
            elif b.endswith(".sr"):
                kind = "reset"
            else:
                kind = "other_slice_data"
            counts[kind] += 1
    for net in nets:
        pairs = [(a.replace(".", "_", 1), b.replace(".", "_", 1)) for a,b in net]
        seen = {b for _,b in pairs}
        roots = {b for a,b in pairs if b in outputs and "slice[" in a}
        destinations = [a for a,b in pairs if "slice[" in b and a in pins]
        if not destinations:
            continue
        root, = roots
        raw = {b:a for a,b in pairs}
        check(len(raw) == len(pairs), "repeated destination")
        for dst in destinations:
            label, pin = pins[dst]
            targets[dst] = [label,pin,root,outputs[root]]
            source = [s for s in table["sites"] if s["resources"][0] == label]
            check(source and all(s["pins"][pin] == outputs[root] for s in source), "pin/net disagreement")
            trail = []
            visited = set()
            end = dst
            while end != root:
                check(end not in visited and end in raw, "cycle or missing predecessor")
                visited.add(end)
                src = raw[end]
                x,y,name = split(end)
                a,b,local = split(src)
                key = (a-x,b-y,local)
                options = profiles.get(name,{})
                possible = conductors.possible(src,seen,nodes,incoming[end])
                if end in borrowed:
                    check(not possible and borrowed[end][0] == src and src in seen, "ambiguous pass")
                    records[end] = borrowed[end]
                    trail.append(end)
                    end = src
                    pass_uses += 1
                    continue
                if bridge and len(possible) > 1 and src not in nodes:
                    observed = conductors.at_site(x, y, name, key, aliases, incoming)
                    if observed:
                        u,v,label = observed
                        candidate = f"x{x+u}y{y+v}_{label}"
                        if possible.count(candidate) == 1:
                            possible = [candidate]
                            resolved += 1
                if not tile(x,y):
                    reason = "outside"
                elif len(possible) != 1:
                    reason = ("no_edge" if not possible else
                              "parallel" if len(set(possible)) == 1 else "multiple")
                elif not options:
                    reason = "unknown_field"
                elif key not in options:
                    reason = "unknown_source"
                elif sum(code == options[key] for code in options.values()) != 1:
                    reason = "ambiguous_code"
                elif not any(options[key].values()):
                    reason = "zero_code"
                else:
                    base = locate(f"x{x}y{y}z0")[0]
                    values = {base+k:v for k,v in options[key].items()}
                    check(protected.isdisjoint(values), "protected logic/clock bit")
                    candidate = (possible[0], values)
                    check(records.setdefault(end,candidate) == candidate, "wire contention")
                    trail.append(end)
                    end = possible[0]
                    continue
                stats[reason] += 1
                break
            else:
                check(trail, "empty route")
                stats["verified"] += 1
                paths[dst] = trail
    check(set(targets) == pins.keys() and counts["eligible"] == len(pins), "missing receiver")
    used = sorted({n for path in paths.values() for n in path})
    active = {dst:records[dst] for dst in used}
    drivers = {targets[d][2] for d in paths}
    # Native graph edges always begin on actual electrodes. Extra choices
    # are direct taps of driven outlets only, never inferred exit aliases.
    fields = set()
    choices = {}
    for dst, (src, writes) in active.items():
        check(fields.isdisjoint(writes), "selector overlap")
        fields.update(writes)
        choices[dst] = {src: writes}
        if dst in borrowed:
            continue
        x, y, name = split(dst)
        base = locate(f"x{x}y{y}z0")[0]
        codes = profiles[name]
        check(all({base+p for p in row} == set(writes) for row in codes.values()), "field shape")
        if dst not in paths:
            continue
        for electrode in sorted(drivers & set(incoming[dst])):
            a, b, label = split(electrode)
            code = codes.get((a-x, b-y, label))
            if electrode == src or incoming[dst].count(electrode) != 1 or not code or not any(code.values()):
                continue
            if sum(row == code for row in codes.values()) != 1:
                continue
            values = {base+k:v for k,v in code.items()}
            check(values not in choices[dst].values(), "alternative alias")
            choices[dst][electrode] = values
    if not bridge:
        check(len(fields) == 1307 and len(paths) == 57 and len(active) == 130, "changed pilot scope")
    fanout = Counter(targets[d][3] for d in paths)
    distribution = Counter(len(path) for path in paths.values())
    kinds = Counter("counter" if name.startswith("q") else "increment" if name[0] in "sd" and
                    name[1:].isdigit() else "feedback" for _,_,_,name in (targets[d] for d in paths))
    plan = dict(active=active, signals=outputs, target=targets, paths=paths, choices=choices,
                passes=borrowed)
    return plan, dict(terminals=counts, wires=len(drivers), steps=len(active), outcomes=stats,
                declared_passes=len(borrowed), pass_visits=pass_uses, resolved=resolved,
                routed_passes=len(borrowed.keys() & active.keys()),
                destinations_with_choices=sum(len(v) > 1 for v in choices.values()),
                alternatives=sum(len(v)-1 for v in choices.values()), receivers=kinds,
                by_length=distribution, fanout=Counter(fanout.values()), tick=fanout["tick"],
                selected_bits=sum(len(values) for _,values in active.values()),
                total_hops=sum(map(len,paths.values())), cross=sum(any(
                    point.split("_")[0] != active[point][0].split("_")[0] for point in path)
                    for path in paths.values()))


def extend(table, text, profiles, locate, previous):
    original = {name: len(codes) for name,codes in profiles.items()}
    learn.extend(profiles)
    plan, result = analyze(table, text, profiles, locate, True)
    before = previous["paths"]
    after = plan["paths"]
    common = before.keys() & after.keys()
    check(all(before[k] == after[k] for k in common), "changed previous path")
    check(all(previous["active"][k] == plan["active"][k] for k in
              previous["active"].keys() & plan["active"].keys()), "changed previous field")
    result["expansion"] = dict(codes=sum(len(options)-original[name] for name,options in profiles.items()),
                                added=len(after.keys()-before.keys()), withdrawn=len(before.keys()-after.keys()),
                                retained=len(common))
    return plan, result


def emit(table, plan):
    paths = plan["paths"]
    signals = plan["signals"]
    check(not set(table["wires"]).intersection(plan["active"]), "name collision")
    for dst in paths:
        label, pin, _, wire = plan["target"][dst]
        for site in table["sites"]:
            if site["resources"][0] == label:
                check(site["pins"][pin] == wire, "wrong wire")
                site["pins"][pin] = dst
    table["revision"] = "routed-observation-2" if plan["passes"] else "routed-observation-1"
    if Path("/extended.json").exists():
        table["revision"] = "routed-observation-3"
    if Path("/targeted.json").exists():
        table["revision"] = "routed-observation-4"
    table["wires"].extend(sorted(plan["active"]))
    added = []
    for dst, options in plan["choices"].items():
        for src, values in sorted(options.items()):
            name = "hop"+str(len(added))
            wire = signals.get(src, src)
            edge = {"from":wire, "to":dst, "name":name,
                    "writes":[dict(bit=p, value=bool(v)) for p,v in sorted(values.items())]}
            if dst in plan["passes"]:
                pool = "pass_"+dst
                table.setdefault("pools", {})[pool] = 1
                edge["claims"] = {pool:1}
            added.append(edge)
    table["switches"].extend(added)
    endpoint = min(paths)
    with Path("/out/device.toml").open("x") as dst:
        for key, value in table.items():
            print(key+"="+toml(value), file=dst)
    # Allow no predecessor of this terminal. A second rejection trial
    # instead leaves its paths available but conflicts with a live LUT bit.
    board = json.loads(Path("/before/base.json").read_text())
    board.setdefault("disabled_switches", []).extend(s["name"] for s in added if s["to"] == endpoint)
    with Path("/out/open.json").open("x") as dst:
        json.dump(board, dst)
    cell, = [s for s in table["sites"] if s["name"] == "segment0"]
    if plan["passes"]:
        check(table["pools"], "no routed pass")
        cell["claims"] = {min(table["pools"]):1}
        with Path("/out/busy.toml").open("x") as dst:
            for key, value in table.items():
                print(key+"="+toml(value), file=dst)
        del cell["claims"]
    setting = cell["writes"][0]
    for edge in added:
        if edge["to"] == endpoint:
            edge["writes"].append(dict(bit=setting["bit"], value=not setting["value"]))
    with Path("/out/conflict.toml").open("x") as dst:
        for key, value in table.items():
            print(key+"="+toml(value), file=dst)


if __name__ == "__main__":
    profiles, locate = gaps.install()
    check(sum(len(next(iter(code.values()))) for code in profiles.values()) == 1042, "wrong calibration")
    table = tomllib.loads(Path("/before/device.toml").read_text())
    text = Path("/divider.pnl").read_text()
    plan, result = analyze(table, text, profiles, locate, "--passes" in sys.argv)
    if Path("/extended.json").exists():
        plan, result = extend(table, text, profiles, locate, plan)
    if Path("/targeted.json").exists():
        import targeted
        plan, result = targeted.expand(table, text, profiles, locate, plan)
    emit(table, plan)
    print(json.dumps(result, indent=2))
