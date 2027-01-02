"""Build a two-site projection from prior measurements only, or verify later controls."""
from collections import defaultdict
import json
from pathlib import Path
import re

import chain
import check as reference
from frames import check
import pins
import predict
import projection
from readback import reject


def derive():
    pads = reference.pads(Path("/package/td.log").read_text(errors="replace"))
    locate = predict.predictor(pads)
    profiles = defaultdict(lambda: defaultdict(dict))
    for name, delta, roles in json.loads(Path("/inferred.json").read_bytes()):
        for (dx, dy, label), value in roles:
            profiles[name][dx,dy,label][delta] = value
    requested = set()
    for start, end, spans in chain.WINDOWS.values():
        requested.add(start+"_f0")
        requested.add(end+("_b2" if start == end else "_a2"))
        requested.update(start+"_"+span for span in spans if span)
    rows = {}
    with Path("/full.dmp").open() as f:
        for line in f:
            vertex, _, edges = line.partition(":")
            if vertex in requested:
                rows[vertex] = edges.split()
    check(rows.keys() == requested, "vertices")
    return locate, profiles, rows


def paths(start, end, spans, locate, profiles, rows):
    results = []
    for span in spans:
        links = [(start,"f0",start,span),(start,span,end,"a2")] if span else [(start,"f0",end,"b2")]
        edges = []
        for a, src, b, dst in links:
            check(rows[a+"_"+src].count(b+"_"+dst) == 1, "directed edge")
            check(a+"_"+src not in rows[b+"_"+dst], "reverse exists")
            label = src.replace("beg","end") if a != b else src
            choices = profiles[dst]
            check((0,0,label) in choices, "unseen alias")
            writes = choices[0,0,label]
            check(writes and sum(candidate == writes for candidate in choices.values()) == 1,
                  "ambiguous driver")
            base = locate(b+"z0")[0]
            edges.append((a+"_"+src,b+"_"+dst, {base+d:v for d,v in writes.items()}))
        results.append(edges)
    return results


def declaration(label, trial, start, end, routes, tables):
    template = Path("/window.toml").read_text()
    recipe = template[template.index("[recipe]"):template.index("[modes.read]")]
    letters = "abcd"
    head, tail = start+"_f0",end+"_f2"
    local = start==end
    wires = set()
    inventory = []
    entries = [recipe, '[modes.read]\nrole="input"\noutput="drive"',
               '[modes.send]\nrole="output"\ninput="sense"']
    for j,(pin,pad) in enumerate(chain.PINS.items()):
        role, port = ("send","sense") if pin == "y" else ("read","drive")
        entries.append(f'[[sites]]\nname="pad_{pin}"\nx=0\ny={j}\nmode="{role}"\npad="{pad}"\n'
                       f'resources=["{pin}"]\npins={{{port}="{pin}"}}')
        inventory.append(pin)
        wires.add(pin)

    def switch(a,b, settings):
        fields = [f"{{bit={bit},value={json.dumps(bool(v))}}}" for bit,v in sorted(settings.items())]
        entries.append(f'[[switches]]\nname="s{len(entries)}"\nfrom="{a}"\nto="{b}"\n'
                       f'writes=[{",".join(fields)}]')
        wires.update((a,b))

    for site, position, lane, output, source in [("first",start,0,head,letters),
                                                 ("second",end,2,tail,"e-fg" if local else "-efg")]:
        x, y = map(int, re.fullmatch(r"x(\d+)y(\d+)", position).groups())
        entries.append(f'[modes.{site}]\nrole="logic"\ninputs=["a","b","c","d"]\noutput="q"\nresult="out"\n'
                       'nodes=[{name="out",op="table",address=["a","b","c","d"],offsets='
                       +json.dumps(tables[site])+'}]')
        mapping = [f'q="{output}"']
        wires.add(output)
        for pin, driver in zip(letters,source,strict=True):
            wire = position+"_"+pin+str(lane)
            wires.add(wire)
            mapping.append(f'{pin}="{wire}"')
            if driver != "-":
                switch(driver,wire,{})
        entries.append(f'[[sites]]\nname="{site}"\nmode="{site}"\nx={x}\ny={y}\nbase=0\n'
                       f'resources=["{site}"]\npins={{{",".join(mapping)}}}')
        inventory.append(site)
    switch(tail, "y", {})
    for edges in routes:
        for i, (a,b, fields) in enumerate(edges):
            if i == 0 and trial == "cut":
                continue
            if i == 0 and trial == "reverse":
                a,b = b,a
            switch(a,b,fields)
    text = ('schema=2\npart="cascade_window"\npackage="observed"\nrevision="pair-1"\n'
            'requires=["logic","routing","frames"]\nbits=4915136\n'
            f'wires={json.dumps(sorted(wires))}\nresources={json.dumps(inventory)}\n')
    out = Path("/model")/label/trial
    out.mkdir(parents=True)
    with (out/"device.toml").open("x") as f:
        f.write(text+"\n"+"\n\n".join(entries)+"\n")
    with (out/"pins.json").open("x") as f:
        json.dump(dict(part="cascade_window",package="observed",pins=chain.PINS), f)


def logic(first, second, local):
    expected = []
    for row in range(16):
        e, h = ((row & 1, (row>>1)&1) if local else ((row>>1)&1, row & 1))
        expected.append((second >> ((row & 12) + 2*h + e)) & 1)
    return first, sum(v << i for i, v in enumerate(expected))


def recover(data, tables, routes, local, first, second):
    def rows(fields):
        return sum(pins.at(data, p) << i for i,p in enumerate(fields))

    source, dest = (rows(tables[key]) for key in ("first","second"))
    check((source, dest) == logic(first, second, local), "physical truth")
    for word in range(128):
        h = (source >> (word & 15)) & 1
        e = (word >> 4) & 1
        addr = ((word >> 3) & 12) | (2*h+e if local else 2*e+h)
        logical = (word >> 4 & 1) | ((first >> (word & 15) & 1) << 1) | ((word >> 5) << 2)
        check((dest >> addr & 1) == (second >> logical & 1), "seven inputs")
    matched = [i for i,links in enumerate(routes)
               if all(pins.at(data, pos) == value for _,_,fields in links for pos,value in fields.items())]
    check(len(matched) == 1, "selector")
    return matched[0]


def check_layout(folder, route, left, right, local):
    cells = json.loads((folder/"circuit.json").read_bytes())["cells"]
    layout = json.loads((folder/"layout.json").read_bytes())
    report = json.loads((folder/"report.json").read_bytes())
    check(report["timing"] == "not_verified" and report["board"] == "not_run" and
          report["switches"] == report["unknown_switch_delays"] == 8 + len(route), "timing")
    bindings = report["device_bindings"]
    assigned = {bindings["sites"][site]["name"]: cell for cell,site in zip(cells,layout["sites"],strict=True)}
    check(len(assigned) == len(cells) == 10, "placement")
    nets = {pin: assigned["pad_"+pin]["outputs"]["O"] for pin in "abcdefg"}
    nets["h"] = assigned["first"]["outputs"]["O"]
    for name, drivers, value in [("first", "abcd", left), ("second", "ehfg" if local else "hefg", right)]:
        cell = assigned[name]
        check(cell["kind"] == "lut" and cell["params"] == [value >> i & 1 for i in range(16)], "circuit")
        check(cell["inputs"] == {f"I{i}":nets[p] for i,p in enumerate(drivers)}, "wiring")
    check(assigned["second"]["outputs"]["O"] == assigned["pad_y"]["inputs"]["I"], "output")
    actual = []
    edges = {(e["from"],e["index"]): e["to"] for e in bindings["switches"]}
    for key in layout["routes"][str(nets["h"])]:
        actual.append((bindings["wires"][key[0]],bindings["wires"][edges[tuple(key)]]))
    check(actual == [(a,b) for a,b,_ in route], "real route")


def flip(data, pos):
    index, bit = divmod(pos,3904)
    out = list(data)
    row = bytearray(data[index])
    row[bit//8] ^= 1 << (7-bit%8)
    out[index] = bytes(row)
    return out


def observed(data, fields):
    check(sum(int.from_bytes(block,"big").bit_count() for block in data) ==
          sum(pins.at(data, pos) for pos in fields), "unrelated write")


def check_netlist(text, first, second, local):
    check(text.count("EG_PHY_MSLICE #(") == 2 and text.count("EG_PHY_PAD #(") == 8, "physical cells")
    for instance, ports, output, word in [
        ("producer","abcd","h", first),
        ("consumer","ehfg" if local else "hefg","y_dup_1", second)
    ]:
        cell, = [s.split(");", 1)[0] for s in text.split("EG_PHY_MSLICE #(")[1:]
                 if "\n    "+instance+" (" in s.split(");", 1)[0]]
        check(f".INIT_LUT0(16'b{word:016b})" in cell and ".INIT_LUT1(16'b0000000000000000)" in cell,
              "initial values")
        for pin, driver in zip("abcd", ports, strict=True):
            net = driver if driver == "h" else driver+"_dup_1"
            check(f".{pin}({{1'b0,{net}}})" in cell, "netlist pin")
        check(re.search(r"\.f\(\{open_n\d+," + output + r"\}\)", cell), "netlist output")
    for pin in "abcdefg":
        check(f".ipad({pin}),\n    .di({pin}_dup_1)" in text, "pad input")
    check(re.search(r"\.do\(\{(?:open_n\d+,){3}y_dup_1\}\),\s*\.opad\(y\)", text), "pad output")


def vendor(root, locations, words):
    check(json.loads((root/"sample.json").read_bytes())["steps"][0]["exit_code"] == 0, "TD exit")
    start, end = locations
    local = start == end
    pin = "b" if local else "a"
    log = (root/"td.log").read_text(errors="replace")
    check("Build number = 6.2.3.218141" in log and not re.search("error:|warning:", log, re.I), "tool")
    check("import_device eagle_s20.db -package EG4S20NG88 -speed NA" in log and
          "set_param flow thread 1" in log and "set_param place seed 1" in log, "options")
    check("2 mslices, 0 lslices, 8 pads, 0 brams, 0 dsps" in log, "resources")
    count, = re.findall(r"Init pips completely, net num: 10, pip num: (\d+)", log)
    drc = log.split('start command "report_route_status -drc -file status.rpt"')[1]
    check(all("End Stage "+str(i)+" | Run " in drc for i in range(6,11)), "route checks")
    td = root/"td"
    for stage in ("gate","route"):
        check_netlist((td/(stage+".v")).read_text(), *words, local)
    area = (td/"route.area").read_text()
    pad_map = re.findall(r"^\s*(\w+)\s+(INPUT|OUTPUT)\s+P(\d+)\s+LVCMOS33\s", area, re.M)
    check(sorted(pad_map) == [(p,"OUTPUT" if p=="y" else "INPUT",n) for p,n in chain.PINS.items()],
          "pin mapping")
    check(re.search(r"^#reg\s+0\s", area, re.M), "unexpected state")
    text = (td/"design.pnl").read_text()
    head, *blocks = text.split("\n\tnet ")
    for i, (instance, tile) in enumerate((("producer", start), ("consumer", end))):
        cell = head.split("\n\tinstance "+instance+"\n")[1].split("\n\t}")[0]
        check(f"location {tile}_{i};" in cell and "model mslice;" in cell and "MODE:LOGIC" in cell
              and "ALUTYPE=NONE" in cell and "MSFXMUX:OFF" in cell
              and f"INIT_LUT0=16'b{words[i]:016b}" in cell and "INIT_LUT1=16'b0000000000000000" in cell,
              "placed table")
    nets = {}
    for block in blocks:
        name = block.splitlines()[0].strip()
        entries = block.split("\n\t\troute\n\t\t{\n")[1].split("\n\t\t}")[0].splitlines()
        check(name not in nets and entries, "net declaration")
        nets[name] = [tuple(s.strip().removesuffix(";").split(",")) for s in entries]
    check(sum(map(len, nets.values())) == int(count)+26 and len(nets) == 10, "all ten nets")
    for i, (tile, ports) in enumerate(((start,"abcd"), (end, "ehfg" if local else "hefg"))):
        at = f"{tile}.slice[{i}]."
        for p, driver in zip("abcd",ports,strict=True):
            net = driver if driver == "h" else driver+"_dup_1"
            check(nets[net][-1] == (f"{tile}.{p}{2*i}", at+p+"[0]"), "terminal")
            check((f"{tile}.gnd", f"{tile}.{p}{2*i+1}") in nets["_al_n0"] and
                  (f"{tile}.{p}{2*i+1}", at+p+"[1]") in nets["_al_n0"], "unused input")
    check(nets["y_dup_1"][0] == (end+".slice[1].f[0]", end+".f2"), "output net")
    check(nets["h"][0] == (start+".slice[0].f[0]", start+".f0"), "TD internal driver")
    sdf = (td/"route.sdf").read_text()
    check("(TIMESCALE 1ps)" in sdf, "SDF time unit")
    arc, = re.findall(r"\(INTERCONNECT producer/f\[0\] consumer/"+pin+r"\[0\] \((\d+:\d+:\d+)\)\)", sdf)
    bridges = re.findall(r"feedthroughs\s*\{([^}]+)\}", text)
    data = pins.payload((td/"design.bit").read_bytes())
    stripped = re.sub(r"INIT_LUT0=16'b[01]{16}","INIT_LUT0", head[head.index("Pnl Version:"):])
    return data, (stripped, nets, bridges, arc), dict(td_pips=int(count), outside_bridges=len(bridges),
                                                        interconnect_ps=arc)


def compare(label, tables, routes):
    root = Path("/runs")/label
    local = label == "local"
    result = dict(cases={}, controls=[])
    for fault in ("reverse","cut"):
        check(not (root/fault/"delivery").exists() and "E_IMPLEMENT" in (root/fault/"stderr.log").read_text(),
              "fault delivered")
        result["controls"].append(fault)
    for case, (first, second) in chain.EDITS.items():
        folder = root/case/"delivery"
        raw = (folder/"image.bit").read_bytes()
        data = projection.frames(raw)
        verify = lambda image: recover(image, tables, routes, local, first, second)
        active = verify(data)
        route = routes[active]
        check_layout(folder, route, *logic(first, second, local), local)
        fields = set(tables["first"] + tables["second"]) | {p for _,_,v in route for p in v}
        observed(data, fields)
        if case == "base":
            baseline = data, raw, active
            check(0 not in fields, "unrelated bit")
            result["controls"] += [
                reject("physical truth", verify, flip(data, tables["first"][10])),
                reject("physical truth", verify, flip(data, tables["second"][0])),
                reject("selector", verify, flip(data, min(route[-1][2]))),
                reject("unrelated write", observed, flip(data, 0), fields),
                reject("CRC 1258", projection.frames, raw[:-5]+bytes([raw[-5]^1])+raw[-4:])]
            check(verify(data) == active, "restore")
        check(active == baseline[2], "route changed")
        delta = pins.changes(data, baseline[0])
        want = {"first":{tables["first"][10]}, "second":{tables["second"][0],tables["second"][15]}}
        check(delta == want.get(case,set()), "native change")
        if case == "restore":
            check(raw == baseline[1], "rollback")
        result["cases"][case] = dict(path=active, selectors=len(fields)-32, hops=len(route),
                                      changed=len(delta), vectors=128)
        if Path("/vendor").exists():
            start, end, _ = chain.WINDOWS[label]
            image, identity, details = vendor(Path("/vendor")/label/case, (start,end),logic(first,second,local))
            expected = []
            for src, dst, _ in route:
                tile, name = dst.split("_")
                source = src.split("_")[1].replace("beg","end")
                expected.append((tile+"."+source, tile+"."+name))
            check(identity[1]["h"][1:-1] == expected, "different TD interconnect")
            if case == "base":
                reference_data, reference_wiring = image, identity
            check(reference_wiring == identity, "other changes")
            errors = pins.changes(image,data) & fields
            wrong = pins.changes(image,reference_data) ^ delta
            if not errors:
                check(verify(image) == active, "vendor path")
            result["cases"][case].update(details, wrong=len(errors), delta_errors=len(wrong),
                                         matched=not (errors or wrong))
    return result


def main():
    locate, profiles, rows = derive()
    report = {}
    for label,(start,end,spans) in chain.WINDOWS.items():
        routes = paths(start,end,spans,locate,profiles,rows)
        tables = dict(first=locate(start+"z0"), second=locate(end+"z1"))
        check(len(set(tables["first"] + tables["second"])) == 32, "row overlap")
        for path in routes:
            used = tables["first"] + tables["second"] + [p for _,_,fields in path for p in fields]
            check(len(used) == len(set(used)), "selector overlap")
        if Path("/model").exists():
            for trial in ("full","cut","reverse"):
                declaration(label,trial,start,end,routes,tables)
            report[label] = dict(routes=len(routes), fields=[[len(v) for _,_,v in path] for path in routes])
        else:
            report[label] = compare(label, tables, routes)
    print(json.dumps(report, indent=2))
    if Path("/vendor").exists() and not all(
        row["matched"] for trial in report.values() for row in trial["cases"].values()
    ):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
