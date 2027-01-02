"""Match observations of complete routes, never assign a cause to a single PIP."""
from collections import defaultdict
from dataclasses import dataclass
import json
from pathlib import Path
import re
import sys

from frames import check, crc16
from readback import connections, delta, netlist, payload, reject, truth
import check as reference
import graph
import projection

ORDERS = dict(first="2345", ab="3245", cd="2354", both="3254")
TABLE = 0x0962


@dataclass
class Observation:
    routes: dict
    sdf: str
    delays: dict
    data: list
    hardware: list
    pinned: str


def observe(root, order, table, pads, fabric, *, pip_count=32, pair_count=45, site=("1", "56", "0"),
            output="10"):
    check(json.loads((root/"sample.json").read_bytes())["steps"][0]["exit_code"] == 0, "TD exit")
    init = truth({i for i in range(16) if (table >> i) & 1})
    folder = root / "td"
    log = (root/"td.log").read_text(errors="replace")
    connections(log, init, pips=pip_count, site=site)
    x, y, z = site
    pos = f"x{x}y{y}"
    actual = [*order, output]
    hardware = []
    for stage in ("gate", "route"):
        area = (folder / (stage+".area")).read_text()
        counts = dict(re.findall(r"^#(\w+)\s+(\d+)", area, re.M))
        check(dict(lut="2", reg="0", pad="5", bram="0").items() <= counts.items(), "area")
        if stage == "route":
            bindings = re.findall(r"^\s*(\w+)\s+(INPUT|OUTPUT)\s+P(\d+)\s+LVCMOS33\s", area, re.M)
            check(sorted(bindings) == [(pin, "INPUT", num) for pin, num in zip("abcd", order, strict=True)]
                  + [("y","OUTPUT",output)], "package binding")
        rtl = netlist((folder / (stage+".v")).read_text(), init)
        check(re.findall(r'\.LOCATION\("P(\d+)"\)', rtl) == actual, "netlist pin")
        hardware.append(re.sub(r'\.LOCATION\("P\d+"\)', ".LOCATION", rtl))

    pnl = (folder/"design.pnl").read_text()
    header, *nets = pnl.split("\n\tnet ")
    check(pnl.count("Pnl Version: 2.0") == 1 and "package EG4S20NG88;" in header
          and f"location {pos}_{z};" in header and header.count("INIT_LUT0="+init) == 1, "physical instance")
    attrs = re.findall(r"^\s+(?:input|output) (\w) (\w+) (\w+);$", header, re.M)
    check([pin for pin, _, _ in attrs] == list("abcdy"), "interface")
    signatures = {}
    for (pin, loc, site), num in zip(attrs, actual, strict=True):
        check(site == pads["p"+num][0], "package site")
        tile, offset = loc.split("_")
        inst = header.split("\tinstance "+pin+"_syn_2\n")[1].split("\n\t}")[0]
        check("location "+loc+";" in inst and "LOCATION:P"+num+"\n" in inst, "placement")
        signatures[pin] = f"{tile}_pad[{offset}]"
    pinned = pnl[pnl.index("Pnl Version:"):].replace("INIT_LUT0="+init, "INIT_LUT0")
    hardware.append(pinned.split("\tinstance a_syn_2")[0].split("\tinstance element")[1])
    device, rows = fabric
    routes = {}
    for net in nets:
        name = net.splitlines()[0].strip()
        sig = "zero" if name == "_al_n0" else name.removesuffix("_dup_1")
        check(sig not in routes, "duplicate net")
        group = net.split("\n\t\troute\n\t\t{\n")[1].split("\n\t\t}")[0]
        values = re.findall(r"^\s*([^,\s]+),([^;\s]+);$",group,re.M)
        check(values and len(values) == len(group.splitlines()), "PNL syntax")
        path = tuple((a.replace(".", "_", 1), b.replace(".", "_", 1)) for a, b in values)
        routes[sig] = path
        if sig == "zero":
            graph.constant(path, rows, device)
            continue
        check(sig in signatures and name == sig+"_dup_1", "user net")
        start = f"{pos}_slice[{z}].f[0]" if sig == "y" else signatures[sig]+".di"
        end = signatures[sig]+".do[0]" if sig == "y" else f"{pos}_slice[{z}].{sig}[0]"
        check((path[0][0],path[-1][1]) == (start,end), "path terminals")
        graph.trace(path, rows, device)
    check(len(routes) == 6 and sum(map(len, routes.values())) == pair_count, "PNL count")
    sdf = re.sub(r"^\s*\(DATE [^\n]+$", "", (folder/"route.sdf").read_text(), flags=re.M)
    arcs = re.findall(r"\(INTERCONNECT (\w)_syn_2/di element/\1\[0\] \((\d+:\d+:\d+)\)\)", sdf)
    check(len(arcs) == 4 and set(dict(arcs)) == set("abcd"), "SDF input arcs")
    hardware.append(re.sub(r"(_syn_2/di element/\w\[0\] )\(\d+:\d+:\d+\)", r"\1", sdf))
    data = payload((folder/"design.bit").read_bytes())
    return Observation(routes, sdf, dict(arcs), data, hardware, pinned)


def at(frames, address):
    byte, bit = divmod(address, 8)
    return (frames[byte//488][byte%488] >> (7-bit)) & 1


def changes(a, b):
    offsets = set()
    for index, mask in delta(a, b).items():
        while mask:
            low = mask & -mask
            offsets.add(3904*index + 3904-low.bit_length())
            mask ^= low
    return offsets


def controls():
    pads = reference.pads(Path("/package/td.log").read_text(errors="replace"))
    with Path("/full.dmp").open() as f:
        names, _, rows, _ = graph.graph(f, graph.DEVICE, graph.WINDOW)
    fabric = names, rows
    cases = {key: observe(Path("/controls") / key, order, TABLE, pads, fabric)
             for key, order in ORDERS.items()}
    original = cases["first"]
    calibration = Path("/planes/first/td/design.pnl").read_text()
    calibration = calibration[calibration.index("Pnl Version:"):].replace("INIT_LUT0="+truth(
        {i for i in range(16) if TABLE & (1 << i)}), "INIT_LUT0")
    check(original.pinned == calibration, "prior baseline")
    for key, case in cases.items():
        check(original.hardware == case.hardware, "physical properties")
        edits = "".join(x for x in "abcdy" if case.routes[x] != original.routes[x])
        check(edits == dict(first="", ab="abc", cd="cd", both="abcd")[key], "changed routes")
        check(case.routes["zero"] == original.routes["zero"], "constant changed")
        swap = key in ("ab", "both")
        check(case.delays == dict(a="415:479:479" if swap else "547:626:626",
                                  b="561:631:631" if swap else "427:482:482",
                                  c="509:602:602", d="269:326:326"), "delay triplets")
    check(cases["ab"].routes["c"][0] == original.routes["c"][0] and
          cases["ab"].routes["c"][-1] == original.routes["c"][-1], "parallel terminals")
    for pin in "abcd":
        single = cases["ab" if pin in "ab" else "cd"]
        check(cases["both"].routes[pin] == single.routes[pin], "combined path")
    first, second, both = [changes(cases[name].data, original.data) for name in ("ab", "cd", "both")]
    check((len(first), len(second), len(both)) == (26, 12, 30), "route differences")
    check(len(first & second) == 7 and len((first ^ second) ^ both) == 10, "coupling")
    locs, inverted, *_ = reference.calibration()
    check(not any(inverted), "polarity")
    logic = [3904*f + 3903-b for f, b in locs]
    route = first | second | both
    check(len(route) == 32 and route.isdisjoint(logic), "route coverage")
    return cases, logic, route, pads, fabric


def compile_window(cases, route):
    projection.model()
    path = Path("/model/device.toml")
    scaffold = path.read_text().split("[[switches]]")[0]
    path.rename("/model/template.toml")
    scaffold = scaffold.replace("single fixed route", "observed parallel routes")
    scaffold = scaffold.replace("sdf-local-r1", "sdf-pairs-r1")
    groups = defaultdict(list)
    for key, case in cases.items():
        for pin, pad in zip("abcd", ORDERS[key], strict=True):
            groups[pin, pad, case.routes[pin]].append(key)
    check(len(groups) == 9, "route classes")
    records = {}
    claimed = defaultdict(set)
    for (pin, pad, _), keys in groups.items():
        # A setting is a constraint on the complete route, not a claimed physical selector.
        writes = []
        for addr in sorted(route):
            levels = {at(cases[k].data, addr) for k in keys}
            if len(levels) == 1:
                value, = levels
                writes.append(f"{{bit={addr}, value={'true' if value else 'false'}}}")
                for key in keys:
                    claimed[key].add(addr)
        check(writes, "missing discriminator")
        name = f"p{pad}_{pin}"
        if pad == "4" and pin == "c":
            name += "_"+keys[0]
        delays = {cases[key].delays[pin] for key in keys}
        check(len(delays) == 1, "ambiguous delay")
        delay = delays.pop().split(":")[-1]
        wire = "abcd"[int(pad)-2]
        records[name] = (f'[[switches]]\nname="{name}"\nfrom="{wire}"\nto="x{pin}"\n'
                         f'writes=[{", ".join(writes)}]\ndelay_ps={delay}\n')
    residual, = route - claimed["both"]
    check(all(claimed[k] == route for k in ("first", "ab", "cd")), "missing assignments")
    check([at(v.data, residual) for v in cases.values()] == [1,1,1,0], "unclaimed bit")
    # Preserve the measured output path and frame recipe; the declarations
    # differ only by a removed alternative or a changed default in a fault case.
    out_edge = '[[switches]]' + Path("/model/template.toml").read_text().split("[[switches]]")[-1]
    for name in ("main", "p4_c_first", "p4_c_ab", "wrong_default"):
        root = Path("/model") / name
        root.mkdir()
        header = scaffold.replace("ones = []", f"ones = [{residual}]") if name == "wrong_default" else scaffold
        body = "".join(value for switch, value in records.items() if switch != name)
        with (root/"device.toml").open("x") as f:
            f.write(header + body + out_edge)


def trials():
    for tag, table in [("", TABLE), ("other_", 0xA6C5), ("new_", 0x8963)]:
        for key in ORDERS:
            yield tag+key, key, table, "main", False
    for name in ("restore", "rollback"):
        yield name, "first", TABLE, "main", False
    for disconnect in ("first", "ab"):
        for key in ORDERS:
            yield f"drop_{disconnect}_{key}", key, TABLE, "p4_c_"+disconnect, key == disconnect
    yield "wrong_default", "both", TABLE, "wrong_default", False
    yield "recover", "first", TABLE, "main", False


def jobs():
    runs = []
    for name, key, table, package, bad in trials():
        pins = dict(zip("abcdy", (*ORDERS[key], "10"), strict=True))
        runs.append(dict(name=name, table=table, package=package, reject=bad,
                         pins=dict(part="observed_table", package="local_window", pins=pins)))
    return dict(runs=runs)


def check_delays(cells, timing, case):
    delays = {}
    expected = {}
    for p in timing["paths"]:
        check(p["class"] == "feedthrough" and p["status"] == "unconstrained", "path class")
        check(cells[p["to"]]["name"] == "y", "path endpoint")
        pin = cells[p["from"]]["name"]
        delay = int(case.delays[pin].split(":")[-1])
        expected[pin] = 1831 + delay + dict(a=408, b=333, c=251, d=205)[pin] + 995 + 4724
        delays[pin] = p["delay_ps"]
        check(len(p["arcs"]) == 3 and len(p["routes"]) == 2, "path shape")
        links = [timing["routes"][i] for i in p["routes"]]
        check([r["delay_ps"] for r in links] == [delay,995], "net delay")
    check(sorted(delays) == list("abcd") and len(timing["paths"]) == 4, "path coverage")
    check(delays == expected, "total delay")
    return delays


def check_placement(folder, key, table, case):
    cells, timing = projection.circuit(folder, table)
    layout = json.loads((folder/"layout.json").read_bytes())
    bindings = json.loads((folder/"report.json").read_bytes())["device_bindings"]
    names = {(s["from"],s["index"]): s["name"] for s in bindings["switches"]}
    routes = {}
    for cell, index in zip(cells, layout["sites"], strict=True):
        place = bindings["sites"][index]
        if cell["kind"] == "lut":
            check(place["name"] == "function", "logic site")
            pin, pad = "y", "10"
        elif cell["kind"] == "output":
            check(place["pad"] == "10", "output site")
            continue
        else:
            pin = cell["name"]
            pad = ORDERS[key]["abcd".index(pin)]
            check(place["pad"] == pad, "wrong input site")
        hop, = layout["routes"][str(cell["outputs"]["O"])]
        routes[pin] = names[tuple(hop)]
    expected = {pin: f"p{pad}_{pin}" for pin,pad in zip("abcd",ORDERS[key], strict=True)}
    if key in ("first","ab"):
        expected["c"] += "_"+key
    check(routes == dict(expected, y="fixed_y"), "selected path")
    delays = check_delays(cells, timing, case)
    return cells, timing, delays


def replay(native, codes, logic, order, table):
    candidates = [key for key, code in codes.items()
                  if all(at(native, a) == value for a,value in code.items())]
    check(len(candidates) == 1, "route code")
    wiring = ORDERS[candidates[0]]
    truth_rows = [at(native, a) for a in logic]
    check(truth_rows == [(table >> i) & 1 for i in range(16)], "truth data")
    for physical in range(16):
        a, b, c, d = ((physical >> (int(pin)-2)) & 1 for pin in order)
        expected = (table >> (a + b*2 + c*4 + d*8)) & 1
        selected = sum(((physical >> (int(pin)-2)) & 1) << bit for bit,pin in enumerate(wiring))
        check(truth_rows[selected] == expected, "pad function")
    check(wiring == order, "route binding")


def verify_route(path, expected):
    check(path == expected, "ordered route")


def audit(cases, logic, route, pads, fabric):
    base = cases["first"]
    codes = {key: {a: at(v.data,a) for a in route} for key,v in cases.items()}
    rejected, results = [], {}
    expected_changes = dict(first=0,ab=26,cd=12,both=30)
    for name, key, table, package, bad in trials():
        folder = Path("/native") / name / "delivery"
        case = cases[key]
        if bad:
            check(not folder.exists(), "unexpected delivery")
            rejected.append(name)
            continue
        cells, timing, delays = check_placement(folder,key,table,case)
        raw = (folder/"image.bit").read_bytes()
        data = projection.frames(raw)
        if name == "wrong_default":
            rejected.append(reject("route code", replay, data, codes, logic, ORDERS[key], table))
            check(len(changes(data, projection.frames(Path("/native/both/delivery/image.bit").read_bytes()))) == 1,
                  "default footprint")
            continue
        replay(data, codes, logic, ORDERS[key], table)
        if name == "first":
            template = raw
            initial = data
        if name in ("restore", "rollback", "recover"):
            check(raw == template, "restore")
        if name == "ab":
            rejected.append(reject("pad function", replay, data, codes, logic, ORDERS["first"], table))
            rejected.append(reject("ordered route", verify_route, base.routes["c"], case.routes["c"]))
            lost = bytearray(raw)
            position = min(changes(data,initial))
            frame, off = divmod(position,3904)
            offset = 8 + frame*496
            lost[offset+off//8] ^= 128 >> (off%8)
            prefix = raw[2:6] if frame == 0 else b""
            lost[offset+488:offset+490] = crc16(prefix + lost[offset:offset+488]).to_bytes(2,"big")
            rejected.append(reject("route code", replay, projection.frames(lost), codes, logic, ORDERS[key], table))
            lost[-6] ^= 1
            rejected.append(reject("CRC 1258", projection.frames, lost))
            timing["paths"][0]["delay_ps"] += 1
            rejected.append(reject("total delay", check_delays, cells, timing, case))
            timing["paths"][0]["delay_ps"] -= 1
            check_delays(cells,timing,case)
        if name.startswith("drop_") or name == "recover":
            check(raw == (Path("/native") / key / "delivery/image.bit").read_bytes(), "retained image")
            continue
        td = case
        if name not in ORDERS:
            group = "/new" if name.startswith("new_") or name == "rollback" else "/second"
            td = observe(Path(group)/name, ORDERS[key], table, pads, fabric)
            verify_route(td.routes, case.routes)
            check(td.pinned == case.pinned and td.sdf == case.sdf and td.hardware == case.hardware,
                  "physical control")
        check(changes(td.data, case.data) ==
              {addr for i,addr in enumerate(logic) if ((table ^ TABLE) >> i) & 1}, "LUT control")
        diff = changes(data,initial)
        check(diff == changes(td.data, base.data), "full frame differences")
        check(len(diff) == expected_changes[key] + (table ^ TABLE).bit_count(), "changed count")
        check(sum(int.from_bytes(x,"big").bit_count() for x in data) ==
              sum(codes[key].values()) + table.bit_count(), "other bits")
        results[name] = dict(changed_bits=len(diff), max_ps=delays)
    return dict(revision=projection.REVISION, samples=results, frames=1259, lut_fields=len(logic),
                varied_route_fields=len(route), unclaimed_zero=dict(both=1),
                coupling=dict(single_overlap=7, xor_prediction=24, actual=30, xor_errors=10),
                rejected=rejected, restored=True)


if __name__ == "__main__":
    if __file__ != "/pins.py":
        raise SystemExit("use python3 -B -m experiments.stage197.tdpins.compare")
    points = controls()
    if sys.argv[1] == "calibrate":
        compile_window(points[0], points[2])
        result = jobs()
    else:
        result = audit(*points)
    print(json.dumps(result, indent=2))
