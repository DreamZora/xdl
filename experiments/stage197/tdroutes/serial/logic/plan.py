"""Translate explicit PNL equations into disjoint physical table and outlet obligations."""
from collections import Counter
from pathlib import Path
import json
import re

import check as reference
from frames import check
from predict import predictor
from workloads import parse


def connected(address, physical, selected):
    """Omitted address pins may vary only if the two cofactors are identical."""
    mask = 0
    for i in range(1<<len(physical)):
        index = sum(((i>>physical.index(pin))&1)<<j for j,pin in enumerate(selected))
        value = address >> i & 1
        if any((i>>j)&1 and p not in selected for j,p in enumerate(physical)):
            check(value == (mask >> index & 1), "an omitted pin changes the function")
        elif value:
            mask |= 1<<index
    return "".join(str(mask>>row & 1) for row in range(1<<len(selected)))


def paired(low, high):
    return "".join(str((high >> (i>>4 & 15) if i&256 else low >> (i&15)) & 1) for i in range(512))


def build(summary):
    locate = predictor(reference.pads(Path("/package/td.log").read_text(errors="replace")))
    fields = json.loads(Path("/fields.json").read_bytes())
    controls = json.loads(Path("/selectors.json").read_bytes())
    auxiliary = json.loads(Path("/auxiliary.json").read_bytes())
    text = Path("/serial.pnl").read_text()
    sample = json.loads(Path("/sample.json").read_bytes())
    check(sample["case"]["strategy"] == "timing" and sample["case"]["seed"] == 23, "identity")
    parsed = parse(text,sample["route_input"],"yadan_monitor")
    ledger = json.loads(Path("/ledger.json").read_bytes())
    check(ledger["schema"] == 1 and ledger["target"] == "yadan_monitor/timing-23", "ledger")
    terminals = {r["id"]:r for r in ledger["rows"]}
    roots = {r["root"] for r in terminals.values() if r["group"] == "logic"}
    origin = locate("x1y56z0")[0]
    functions = {}
    occupied = set()
    used = set()
    kinds = Counter()
    tables = 0
    for instance in text.split("\n\tinstance ")[1:]:
        block = instance.split("\n\t}")[0]
        if "model lslice;" not in block and "model mslice;" not in block:
            continue
        (tile,z), = re.findall(r"location (x\d+y\d+)_(\d);",block)
        site = tile+"z"+z
        mode, rows = parsed[site]
        if mode == "no_mode" and not rows:
            continue
        check(mode == "LOGIC" and rows, "unsupported slice mode")
        attrs = dict(re.findall(r"^\s+(\w+)[:=](.+)$", block, re.M))
        start = locate(tile+"z0")[0]
        shift = start-origin
        wide = attrs.get("MSFXMUX") == "ON"
        letter = "L" if z in "23" else "M"
        check(not wide or letter == "M", "unexpected auxiliary mux")
        base = tile+"_slice["+z+"]."

        def pins(lane, chars):
            return [base+k+"["+str(lane)+"]" for k in chars]

        def table(key):
            if letter == "M" and key=="F0":
                addr = locate(site)
            else:
                addr = [p+shift for p in fields["z"+z+"_"+key]]
            return [[p, (rows[key]>>i)&1] for i,p in enumerate(addr)]

        covered = set()
        for lane in (0,1):
            suffix = str(lane)
            f = "F"+suffix
            if f not in rows or (wide and lane==1):
                continue
            g = "G"+suffix
            name = site+"q"+suffix
            control = []
            if wide:
                keys = ["F0","F1"]
                required = pins(0,"abcd")+pins(1,"abcd")+pins(0,["mi"])
                check(all(pin in terminals for pin in required), "dual-bank physical pins")
                check(all(terminals[a]["net"] == terminals[b]["net"]
                          for a,b in zip(required[:4],required[4:8],strict=True)), "nonparallel inputs")
                truth = paired(rows["F0"],rows["F1"])
                control = [[start+int(d),v] for d,v in auxiliary[z].items()]
                kind = "M_FX"
            else:
                keys = [f,g] if letter=="L" else [f]
                all_pins = pins(lane,"abcde" if letter=="L" else "abcd")
                required = [pin for pin in all_pins if pin in terminals]
                truth = connected(rows[f] | (rows.get(g,0)<<16),all_pins,required)
                kind = letter+"_F"
                if letter=="L":
                    key = "LSFMUX"+suffix
                    check(attrs.get(key)=="FUNC5", "wrong L outlet")
                    choices = [(key,"FUNC5")]
                    if lane==0:
                        choices.append(("MODE","LOGIC"))
                    control = [[start+d,v] for k,val in choices for d,v in controls[z][k][val]]
            output = tile+("_fx" if wide else "_f")+str(int(z)*2+lane)
            signal = "FX" if wide else "F"
            register = attrs.get("REG"+suffix+"_SD")==signal
            check(output in roots or register, "unobserved output")
            check(all(k in terminals for k in required) and used.isdisjoint(required), "ambiguous terminals")
            used.update(required)
            covered.update(keys)
            tables+=len(keys)
            writes = [w for k in keys for w in table(k)] + control
            addresses = {p for p,v in writes}
            check(len(addresses)==len(writes) and occupied.isdisjoint(addresses), "overlapping function")
            occupied.update(addresses)
            kinds[kind] += 1
            functions[name] = dict(inputs=required, output=output, truth=truth, writes=writes,
                                   kind=kind, registered=register, routed=output in roots)
        check(covered == rows.keys(), "missing table")
    check({r["id"] for r in terminals.values() if r["kind"]=="logic_input"} <= used, "lost input")
    check(roots <= {row["output"] for row in functions.values()}, "lost output")
    check(len(used)==339 and tables==149 and kinds==dict(M_F=27,M_FX=10,L_F=51), "count")
    summary.update(types=kinds, inputs=len(used), outputs=len(functions), roots=len(roots),
                   registered=sum(row["registered"] for row in functions.values()),
                   tables=tables, table_bits=tables*16, controls=len(occupied)-tables*16,
                   positions=len(occupied), rows=sum(len(row["truth"]) for row in functions.values()))
    with Path("/out/functions.json").open("x") as stream:
        json.dump(dict(schema=1,target=ledger["target"],functions=functions),stream)


if __name__ == "__main__":
    result = {}
    try:
        build(result)
    finally:
        print(json.dumps(result,indent=2))
