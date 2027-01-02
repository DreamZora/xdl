"""Decode the physical tables first. Evaluate Boolean products independently by row."""
from collections import Counter
from copy import deepcopy
from pathlib import Path
import re
import json

import check as reference
from fanout import flip
from frames import check, parse
from pins import at
from predict import predictor
from projection import frames
from readback import reject


def data(name):
    return json.loads(Path("/"+name+".json").read_bytes())


def equation(expr, row):
    levels = dict(zip("ABCD",[(row>>i)&1 for i in range(4)],strict=True), **{"0":0,"1":1})
    def value(atom):
        if atom in levels:
            return levels[atom]
        check(len(atom)==4 and atom.startswith("~(") and atom.endswith(")"), "term")
        return 1-levels[atom[2]]
    check(expr[0]=="(" and expr[-1]==")", "product")
    return int(any(all(value(a) for a in product.split("*")) for product in expr[1:-1].split("+")))


def declared(text):
    expressions = {}
    for block in text.split("\n\tinstance ")[1:]:
        header = block.split("\n\t}")[0]
        if not re.search(r"model [ml]slice;",header):
            continue
        (tile,z), = re.findall(r"location (x\d+y\d+)_(\d);",header)
        attrs = dict(re.findall(r"^\s+(\w+)[:=](.+)$",header,re.M))
        if attrs.get("MODE")=="LOGIC":
            expressions[tile,z] = attrs
    return expressions


def check_addresses(offered, expected):
    check(len(offered)==len(expected)==len(dict(offered)), "missing or overlapping declaration")
    check(dict(offered)==expected, "incorrect configuration ownership")


def read_image(plan, image, locate, text):
    ledger = data("ledger")
    rows = {r["id"]:r for r in ledger["rows"]}
    fields = data("fields")
    aux = data("auxiliary")
    selections = data("selectors")
    reference_base = locate("x1y56z0")[0]
    counts = Counter()
    decoded = {}
    points = {}
    tables = []
    flags = []
    for (tile,z), attributes in declared(text).items():
        start = locate(tile+"z0")[0]
        wide = attributes.get("MSFXMUX")=="ON"
        five = z in "23"
        for q in (0,1):
            a = "LUTF" if five else "LUT"
            if a+str(q) not in attributes or (wide and q):
                continue
            owner = tile+"z"+z+"q"+str(q)
            check(owner in plan, "missing function")
            record = plan[owner]
            expected = {}
            source = {}
            for bank in range(2 if wide or five else 1):
                slot = ("FG"[bank] if five else "F")+str(q+bank if wide else q)
                expr = attributes["LUT"+(slot if five else slot[1])]
                if not five and slot=="F0":
                    positions = locate(tile+"z"+z)
                else:
                    positions = [b-reference_base+start for b in fields["z"+z+"_"+slot]]
                tables.append(positions)
                truth = []
                for i, p in enumerate(positions):
                    bit = at(image,p)
                    check(bit == equation(expr,i), "physical truth differs")
                    truth.append(str(bit))
                    expected[p] = bit
                source[bank] = "".join(truth)

            prefix = tile+"_slice["+z+"]."
            pins = []
            for lane in ((0,1) if wide else (q,)):
                for key in ("abcde" if five else "abcd"):
                    pin = prefix+key+f"[{lane}]"
                    if pin in rows:
                        pins.append(pin)
            if wide:
                pins.append(prefix+"mi[0]")
                check(record["inputs"] == pins, "physical pin order")
                for i in range(4):
                    check(rows[pins[i]]["root"] == rows[pins[i+4]]["root"],"paired source")
            check(record["inputs"] == pins, "physical pin order")
            stem = "fx" if wide else "f"
            check(record["output"] == tile+"_"+stem+str(2*int(z)+q), "wrong outlet")
            if five or wide:
                codes = []
                if five:
                    for key in (["MODE","LSFMUX0"] if q==0 else ["LSFMUX1"]):
                        codes.extend(selections[z][key][attributes[key]])
                else:
                    codes.extend(aux[z].items())
                for d, value in codes:
                    p = start+int(d)
                    check(at(image,p)==value, "outlet selector")
                    expected[p] = value
                    flags.append(p)
            check_addresses(record["writes"],expected)
            check(points.keys().isdisjoint(expected), "physical overlap")
            points.update(expected)

            values = []
            for vector in range(1<<len(pins)):
                pinval = {pin.split(".",1)[1]:(vector>>j)&1 for j,pin in enumerate(pins)}
                bank = pinval.get("mi[0]",pinval.get(f"e[{q}]",0))
                lane = bank if wide else q
                address = sum(pinval.get(f"{key}[{lane}]",0)<<i for i,key in enumerate("abcd"))
                values.append(source[bank][address])
            check(record["truth"] == "".join(values), "logical row order")
            decoded[owner] = values
            counts["physical_rows"] += len(values)
            if wide:
                counts["reversed_physical_rows"] += sum(v != values[i^256] for i,v in enumerate(values))
                counts["reversed_reachable_rows"] += sum(values[i*17]!=values[256+i*17] for i in range(16))*2
    check(decoded.keys()==plan.keys() and len(decoded)==88 and len(points)==2497 and
          len(tables)==149 and len(flags)==113, "function scope")
    return decoded, points, tables, flags, counts


def check_delivery(root, plan, image, points):
    report = json.loads((root/"report.json").read_bytes())
    check(report["implementation"]=="native" and report["board"]=="not_run" and
          report["timing"]=="not_verified" and report["switches"]==0, "projection boundary")
    layout = json.loads((root/"layout.json").read_bytes())
    cells = json.loads((root/"circuit.json").read_bytes())["cells"]
    sites = report["device_bindings"]["sites"]
    allocated = {sites[i]["name"]:(cell,sites[i]) for cell,i in zip(cells,layout["sites"],strict=True)}
    check(len(allocated)==len(sites)==len(cells)==475,"unmatched cell")
    issued = {}
    row_count = 0
    start = 0
    for idx, (name, record) in enumerate(plan.items()):
        cell, site = allocated[name]
        original = record["truth"]
        if record["kind"]=="M_FX":
            original = "".join(v for i,v in enumerate(original) if i&15==(i>>4)&15)
        check(cell["kind"]=="truth:"+original,"wrong cell function")
        check(site["writes"]==[dict(bit=p,value=bool(v)) for p,v in record["writes"]],"wrong cell setting")
        issued.update(dict(record["writes"]))
        width = len(original).bit_length()-1
        for j in range(width):
            port = f"i{start+j:03}"
            input_cell, terminal = allocated[port]
            check(terminal["pins"]["p"]==site["pins"][f"p{j}"]==input_cell["name"]==port and
                  input_cell["outputs"]["O"]==cell["inputs"][f"I{j}"], "wrong logical pin")
        start += width
        port = f"o{idx:03}"
        output, terminal = allocated[port]
        check(terminal["pins"]["p"]==site["pins"]["q"]==output["name"]==port and
              output["inputs"]["I"]==cell["outputs"]["O"], "wrong output terminal")
        row_count += len(original)
    check(issued==points and row_count==1264 and start==299,"actual cell coverage")
    check(sum(int.from_bytes(row,"big").bit_count() for row in image)==sum(points.values()),"outside window")
    return dict(cells=len(cells),inputs=start,outputs=len(plan),rows=row_count,mapping=report["mapping"])


def verify_field(image,addresses,expected):
    check(all(at(image,p)==expected[p] for p in addresses),"damaged function")


def main(result):
    locate = predictor(reference.pads(Path("/package/td.log").read_text(errors="replace")))
    plan = data("functions")["functions"]
    text = Path("/serial.pnl").read_text()
    vendor = parse(Path("/serial.bit").read_bytes(),"yadan_monitor")
    root = Path("/native/base/delivery")
    raw = (root/"image.bit").read_bytes()
    image = frames(raw)
    decoded, points, tables, flags, counts = read_image(plan,image,locate,text)
    check(read_image(plan,vendor,locate,text)[0]==decoded,"serial image mismatch")
    result.update(revision=Path("/native/revision.txt").read_text().strip(), board="not_run",
                  timing="not_verified", bits=len(points),ones=sum(points.values()),**counts)
    result["native"] = check_delivery(root,plan,image,points)
    check(data("native/report")==dict(base=0,conflict=1,restore=0), "production outcomes")
    result["conflict"] = "E_IMPLEMENT"
    broken = deepcopy(plan)
    paired = next(r for r in broken.values() if r["kind"]=="M_FX")
    pins = paired["inputs"]
    pins[0],pins[4] = pins[4],pins[0]
    result["rejections"] = [reject("physical pin order",read_image,broken,image,locate,text)]
    del pins[1]
    result["rejections"].append(reject("physical pin order",read_image,broken,image,locate,text))
    broken = deepcopy(plan)
    del broken[next(iter(broken))]
    result["rejections"].append(reject("missing function",read_image,broken,image,locate,text))
    missing = [[p,v] for p,v in points.items()]
    missing.remove(next(w for w in missing if w[1]==0))
    result["rejections"].append(reject("missing or overlapping declaration",check_addresses,missing,points))
    result["rejections"].append(reject("outlet selector",read_image,plan,flip(raw,flags[0]),locate,text))
    swapped = deepcopy(plan)
    lane = next(r for r in swapped.values() if r["kind"]=="L_F" and
                r["truth"][:len(r["truth"])//2]!=r["truth"][len(r["truth"])//2:] and len(r["inputs"])==5)
    lane["writes"][:32] = [[p,b] for (p,_),(_,b) in zip(lane["writes"][:32],
                            lane["writes"][16:32]+lane["writes"][:16],strict=True)]
    result["rejections"].append(reject("incorrect configuration ownership",read_image,swapped,image,locate,text))
    for n, group in enumerate(tables):
        reject("damaged function",verify_field,flip(raw,group[n%16]),group,points)
    result["bad_rows"] = len(tables)
    restored = Path("/native/restore/delivery")
    check((restored/"image.bit").read_bytes()==raw,"restore image")
    check(check_delivery(restored,plan,image,points)==result["native"],"restore cells")
    result["restored"] = True
    history = list(Path("/serial").iterdir())
    result["other_layouts"] = dict(count=len(history),
        ripple=sum("MODE:RIPPLE" in p.read_text() for p in history),
        carry_wires=sum(", fci," in p.read_text() for p in history))


if __name__=="__main__":
    result = {}
    try:
        main(result)
    finally:
        print(json.dumps(result,indent=2))
