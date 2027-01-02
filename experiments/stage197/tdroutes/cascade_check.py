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
            if (dx,dy) == (0,0):
                profiles[name][label][delta] = value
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
            check(label in choices, "unseen alias")
            writes = choices[label]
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


if __name__ == "__main__":
    main()
