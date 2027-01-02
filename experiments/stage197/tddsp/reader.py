"""Read only the isolated TD runs, independent expectations and native outputs."""
from itertools import product
import json
from pathlib import Path
import re
import sys
from control import delta, payload, reject
from fixtures import CASES, pins
from frames import check
import projection


def control(case):
    root = Path("/direct" if case in ("raw_00","raw_01","raw_10","raw_11","full_00") else "/held")/case
    check(json.loads((root/"sample.json").read_text())["steps"][0]["exit_code"] == 0,"exit")
    log = (root/"td.log").read_text(errors="replace")
    check("WARNING:" not in log and "ERROR:" not in log, "physical diagnostics")
    text = (root/"td/design.pnl").read_text().split("Pnl Version:")[1]
    sa,sb = case[-2:] if case != "raw_restore" else "00"
    width = 18 if case.startswith("full") else 9
    for field, value in (("SIGNEDAMUX",sa),("SIGNEDBMUX",sb),("MODE",f"MULT{width}X{width}C"),
                         ("SOURCEAMUX","1"),("SOURCEBMUX","1")):
        item = "\t"+field+":"+value+"\n"
        check(text.count(item)==1, "control "+field)
        text = text.replace(item, "\t"+field+"\n")
    return text, payload((root/"td/design.bit").read_bytes())


def bit(blocks, index):
    frame, where = divmod(index, 3904)
    return blocks[frame][where // 8] >> (7-where%8) & 1


def calibrate():
    base, original = control("raw_00")
    mapping = []
    for name in ("full_00","raw_10","raw_01"):
        view, image = control(name)
        check(view == base, "placement and ordered nets")
        (frame, change), = delta(image,original).items()
        check(change.bit_count()==1, "single change "+name)
        index = (frame+1)*3904-change.bit_length()
        mapping.append((index, bit(image,index)))
    check(len(set(i for i,_ in mapping)) == 3, "unique controls")
    return mapping


def train():
    mapping = calibrate()
    def substitute(m):
        idx = int(m[1])
        if idx >= 3:
            return ""
        addr, one = mapping[idx]
        level = one if m[2]=="true" else one^1
        return "{bit="+str(addr)+",value="+str(bool(level)).lower()+"}"
    base = Path("/template").read_text()
    base = re.sub(r"\{bit=(\d),value=(true|false)\}",substitute,base)
    base = re.sub(r"(?:, )+\]","]",base)
    base = base.replace("bits = 8","bits = 4915136").replace("ones = [0, 1, 2]","ones = []")
    base = base.replace("product-r1","controls-only-r1")
    recipe = Path("/format").read_text().split("[recipe]")[1].split("[modes.read]")[0]
    base = base.split("[recipe]")[0]+"[recipe]"+recipe+"[modes.drive]"+base.split("[modes.drive]")[1]
    with Path("/data/device.toml").open("x") as f:
        f.write(base)
    predicted = {name:[one if v else one^1 for v,(_,one) in zip(vals,mapping,strict=True)]
                 for name,vals in (("full_10",[1,1,0]),("full_01",[1,0,1]),("full_11",[1,1,1]),
                                   ("raw_restore",[0,0,0]))}
    with Path("/data/forecast.json").open("x") as f:
        json.dump(predicted,f)


if __name__ == "__main__" and sys.argv[1]=="train":
    train()


def verify():
    from copy import deepcopy
    from review import sample, endpoints, delays, trace, interconnect
    summary = dict(logic={}, matching={}, held={}, faults=[])
    controls = calibrate()
    ref, baseline = control("raw_00")
    forecast = json.loads(Path("/prepared/forecast.json").read_bytes())
    for name in ("raw_00","raw_10","raw_01","raw_11","full_00",*forecast):
        view, vendor = control(name)
        check(view==ref, "same ordered nets")
        info, raw, _, _, _ = sample("/held" if name in forecast else "/direct",name)
        check(vendor==raw, "TD data")
        actual = [bit(raw,i) for i,_ in controls]
        signs = name[-2:] if name!="raw_restore" else "00"
        check(info["signs"]==[signs,signs], "selector identity")
        requested = [int(name.startswith("full")), *map(int,signs)]
        def assert_fields(values, goal, mapping):
            check(len(mapping)==3, "field count")
            check([v ^ (one^1) for v,(_,one) in zip(values,mapping,strict=True)]==goal, "selector")
        assert_fields(actual,requested,controls)
        n = sum(v.bit_count() for v in delta(raw,baseline).values())
        check(sum(requested)==n,"unexpected changes")
        if name in forecast:
            check(forecast[name]==actual, "forecast")
            summary["held"][name]=n
        if name=="full_10":
            summary["faults"].append(reject("selector",assert_fields,actual[:1]+actual[1:][::-1],requested,controls))
            summary["faults"].append(reject("field count",assert_fields,actual,requested,controls[1:]))
            assert_fields(actual,requested,controls)

    pairings = dict(uu="raw_00",ss="raw_11",wide_signed="full_11",wide="full_00",restore="raw_restore")
    for name in ("uu","ss","wide_signed","wide","us","su","restore","pair","first","opposite",
                 "global_pair","global_first","global_opposite"):
        info, raw, pn, sdf, cells = sample("/clocked" if name.startswith("global_") else "/logic",name)
        info["observations"] = trace(name,info)
        summary["logic"][name]=info
        if name=="uu":
            original = raw
            pnl = pn
            for mutation,why in (("missing","output path"), ("MSB","output path")):
                bad = deepcopy(cells)
                p = bad["left_syn_2"][2]["p"]
                if mutation=="missing":
                    p[-1]="open_n0"
                else:
                    p[-1],p[-2]=p[-2],p[-1]
                summary["faults"].append(reject(why,endpoints,bad,name))
            summary["faults"].append(reject("DSP arcs",delays,sdf.replace("a[0] p[0]", "a[0] p[1]",1),
                                            cells,False,False,False))
            missing = re.sub(r"^.*INTERCONNECT .*?$", "", sdf, count=1, flags=re.M)
            summary["faults"].append(reject("routed links",interconnect,missing,cells))
            interconnect(sdf,cells)
            bad = dict(info, signs=["11","11"])
            summary["faults"].append(reject("combination",trace,name,bad))
            check(trace(name,info)==512,"restore trace")
            endpoints(cells,name)
            delays(sdf,cells,False,False,False)
        if name in pairings:
            def route_only(text):
                body = text.partition("Pnl Version:")[2].replace("wide_syn_2", "left_syn_2")
                return re.sub(r"(MODE:MULT(?:9X9|18X18)C|SIGNED[AB]MUX:[01])", "CONTROL", body)
            check(route_only(pn)==route_only(pnl), "same logical route and other attributes")
            source = Path("/prepared/native")/name/"delivery/image.bit"
            image = projection.frames(source.read_bytes())
            if name=="uu":
                first = image
                damaged = bytearray(source.read_bytes())
                damaged[-6] ^= 1
                summary["faults"].append(reject("CRC 1258",projection.frames,damaged))
            check(all(bit(image,i)==bit(raw,i) for i,_ in controls),"actual location")
            check(sum(int.from_bytes(v,"big").bit_count() for v in image)==sum(bit(image,i) for i,_ in controls),
                  "extra fields")
            check(delta(image,first)==delta(raw,original)==delta(control(pairings[name])[1],baseline),
                  "all changed bits")
            summary["matching"][name] = sum(v.bit_count() for v in delta(image,first).values())
        if name=="restore":
            check(raw==original and image==first and pn.split("Pnl Version:")[1]==pnl.split("Pnl Version:")[1],
                  "restore")
        if name=="opposite":
            bad = deepcopy(cells)
            item = next(b for b in bad.values() if b[1].get("CEMUX")=="INV")
            item[1]["CEMUX"]="CE"
            summary["faults"].append(reject("FF enable",endpoints,bad,name))
            endpoints(cells,name)
    summary["rejected_mixed"]=["su","us"]
    summary["same_logic_routes"]=True
    summary["restore"]=True
    return summary


if __name__=="__main__" and sys.argv[1]=="verify":
    print(json.dumps(verify(),indent=2))
