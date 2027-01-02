"""Confirm both table variants only after the predicted writes have been frozen."""
from pathlib import Path
import json
import re

from frames import check, parse
from pins import changes, at
from read_sr import reload
from readback import reject


def inspect(data, entry):
    physical = entry["root"]
    for node in entry["trail"]:
        hop = entry["links"][node]
        decoded = [at(data,p) for p in hop["positions"]]
        check(hop["codes"].count(decoded)==1 and dict(hop["writes"])==dict(zip(hop["positions"],decoded)),
              "selector readback")
        check(hop["src"]==physical, "different signal")
        physical = node
    check(physical==entry["sink"], "wrong terminal")
    table = [at(data,p) for p,_ in entry["writes"]]
    check(len(table)==16 and len(set(table))==1, "nonconstant truth")
    return table[0]


def verify():
    original = parse(Path("/original.bit").read_bytes(),"yadan_monitor")
    images = {}
    predictions = {}
    result = dict(frames=len(original),changed={},restored=False,explicit_netlist=0)
    for label in ("restore","one","zero"):
        route = Path("/prepared",label+".pnl").read_text()
        images[label] = reload("/vendor",label,route)
        if label=="restore":
            check(images[label]==original, "restore all frames")
            result["restored"] = True
            continue
        item = json.loads(Path("/prepared",label+".json").read_bytes())["constant"]
        predictions[label] = item
        image = images[label]
        expected = dict(item["writes"])
        value = int(label=="one")
        check(item["value"]==value and len(expected)==16 and set(expected.values())=={value},"predicted LUT")
        for hop in item["links"].values():
            expected.update(hop["writes"])
        check(len(expected)==35,"predicted scope")
        changed = {p for p,v in expected.items() if at(original,p)!=v}
        difference = changes(original,image)
        check(inspect(image,item)==value,"table readback")
        check(changed==difference,"unrelated frame change")
        result["changed"][label]=len(difference)
        netlist = Path("/vendor",label,"td/route.v").read_text()
        cells = [c.split(");",1)[0] for c in netlist.split("  EG_PHY_MSLICE #(")[1:]]
        driver, = [c for c in cells if " serial_explicit (" in c]
        destination, = [c for c in cells if "elapsed_reg[7]_syn_4 " in c]
        check(re.search(r"\.INIT_LUT1\(16'[Bb]"+str(value)+r"{16}\)",driver) and
              re.search(r"\.f\(\{serial_explicit_q,open_n\d+\}\)",driver),"physical source")
        check(re.search(r"\.mi\(\{open_n\d+,serial_explicit_q\}\)",destination)
              and '.REG0_SD("MI")' in destination and
              re.search(r"\.q\(\{[^,]+,primed\}\)",destination),"actual MI input")
        result["explicit_netlist"] += 1
        reject("selector readback",inspect,original,item)
        check(inspect(image,item)==value, "recover route")
    check(changes(images["one"],images["zero"])=={p for p,_ in predictions["one"]["writes"]},
          "table-only variant")
    result.update(table_only=16,route_bits=19,missing_route_rejections=2)
    print(json.dumps(result,indent=2))


if __name__=="__main__":
    verify()
