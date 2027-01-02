"""Freeze register source and control words without access to the target transfer."""
from collections import Counter
import json
from pathlib import Path
import re

import check as reference
from frames import check
from pins import at, changes
from predict import predictor
from readback import payload
from source_check import calibrate
from access_words import study, adjust, reset_close
from access import access


def read(name):
    return json.loads(Path("/"+name+".json").read_bytes())


def save(name, data):
    with Path("/out", name+".json").open("x") as out:
        json.dump(data, out)


def fx_controls(locate, source):
    extra = {}
    for tag,tile in (("training","x1y56"), ("test","x38y4")):
        shift = locate(tile+"z0")[0]-locate("x1y56z0")[0]
        for z in (0,1):
            masks = {}
            for label in ("base","f","fx","on","both","restore"):
                name = f"{tag}_z{z}_{label}"
                root = Path("/fx",name,name)
                check(json.loads((root/"sample.json").read_bytes())["steps"][0]["exit_code"] == 0,
                      "source reload")
                text = (root/"td/check.pnl").read_text()
                body = text[text.index("Pnl Version:"):]
                image = payload((root/"td/design.bit").read_bytes())
                if label == "base":
                    initial, original = image, body
                    check(f"location {tile}_{z};" in body, "control position")
                mode = "ON" if label in ("on","both") else "OFF"
                selected = {"f":"F","fx":"FX","both":"FX"}.get(label,"MI")
                check(body == original.replace("MSFXMUX:OFF","MSFXMUX:"+mode)
                      .replace("REG0_SD:MI","REG0_SD:"+selected), "control rewiring")
                masks[label] = {p-shift:at(initial,p) for p in changes(initial,image)}
            check(not masks["restore"] and masks["both"] == masks["on"] | masks["fx"]
                  and len(masks["both"] | masks["f"]) == 3 and len(masks["fx"]) == len(masks["on"]) == 1,
                  "dependent mux")
            check(masks["f"] == dict([source[z,0]]), "local F")
            pair, = masks["fx"].items()
            check(extra.setdefault(z,pair) == pair, "remote FX")
    return extra


def pair(point, initial, names):
    return {name:[[point, initial ^ n]] for n,name in enumerate(names)}


def fields(tile,z,lane,locate,source,fx):
    origin = locate(tile+"z0")[0]
    shift = origin - locate("x1y56z0")[0]
    base = read("controls")[z]
    k = int(z)
    entry = {}
    for i,key,choices in ((0,"CLKMUX",("CLK","INV")), (1,"SRMODE",("SYNC","ASYNC")),
                          (4+lane,"REGSET",("RESET","SET"))):
        p,v = base[i]
        entry[key] = pair(p+shift, v, choices)
    for key in ("CEMUX","SRMUX"):
        spec = read("codes")[z][key]
        table = {name:dict(zip(spec["positions"],values,strict=True)) for name,values in spec["codes"].items()}
        if key == "CEMUX" and k >= 2:
            full = {int(p)+locate("x1y56z0")[0]:v for p,v in read("words")[z].items()}
            check(table["1"].items() <= full.items(), "constant word")
            extra, = full.keys()-table["1"].keys()
            for name,code in table.items():
                code[extra] = int(name=="1")
        entry[key] = {name:[[p+shift,v] for p,v in code.items()] for name,code in table.items()}
    p,v = source[k,lane]
    entry["SD"] = pair(p+shift,v,("MI","F"))
    if k < 2 and lane == 0:
        p2,v2 = fx[k]
        entry["SD"]["FX"] = [[p+shift,v],[p2+shift,v2^1]]
        for name in ("F","MI"):
            entry["SD"][name].append([p2+shift,v2])
    return entry


def output_pad(terminals, attrs):
    prefix = "x40y20_pad[1]."
    pins = dict(clk=prefix+"osclk", sr=prefix+"rst", ce=prefix+"ce", data=prefix+"do[0]")
    check(all(pin in terminals for pin in pins.values()), "P52 inputs")
    pad = dict(read("pads")["pads"][terminals[pins["data"]]["sink"]])
    observed = read("settings")
    spec = dict(CLKMUX=("OUTSCLKMUX","CLK",dict(INV="fall")),
                SRMUX=("OUTRSTMUX","RST",{"INV":"neg_reset","0":"no_reset"}),
                CEMUX=("OUTCEMUX","CE",{"INV":"neg_enable","1":"no_enable"}),
                SRMODE=("SRMODE","ASYNC",dict(SYNC="sync")),
                REGSET=("DO_REGSET","SET",dict(RESET="low")),
                DFFMODE=("DO_DFFMODE","FF",dict(NONE="bypass")))
    choices, book = {}, {}
    for key,(attr,base,variants) in spec.items():
        positions = {int(p) for option in variants.values() for p in observed[option]}
        check(all(pad[int(p)] == v for option in variants.values() for p,v in observed[option].items()),
              "pad ownership")
        choices[key] = attrs[attr]
        check(choices[key] == base, "unverified pad mode")
        book[key] = {name:[[p, pad[p] ^ int(str(p) in observed[option])] for p in sorted(positions)]
                     for name,option in ({base:"base"} | variants).items()}
    return dict(**pins,fields=book), choices


def main():
    locate = predictor(reference.pads(Path("/package/td.log").read_text(errors="replace")))
    source = calibrate({},locate)
    fx = fx_controls(locate, source)
    learning, reviewed = study(locate, read)
    incoming = access(Path("/target.pnl").read_text())
    close_offset = reset_close(locate, read)
    ledger = read("ledger")
    check(ledger["schema"] == 1 and ledger["target"] == "yadan_monitor/timing-23", "target")
    terminals = {r["id"]:r for r in ledger["rows"]}
    roots = {r["root"] for r in terminals.values()}
    polarities = read("half")["polarities"]
    logic = read("logic")["functions"]
    registers, selected, writes, owners = {}, {}, {}, {}
    clocks, floating, shared = set(), [], {}
    for raw in Path("/target.pnl").read_text().split("\n\tinstance ")[1:]:
        block = raw.split("\n\t}")[0]
        attrs = dict(re.findall(r"^\s+(\w+)[:=](.+)$",block,re.M))
        if attrs.get("LOCATION") == "P52":
            pad, selected["pad"] = output_pad(terminals, attrs)
        if "DFFMODE" not in attrs:
            continue
        (tile,z), = re.findall(r"location (x\d+y\d+)_([0-3]);",block)
        check(attrs["DFFMODE"]=="FF", "not FF")
        site = tile+"z"+z
        prefix = f"{tile}_slice[{z}]."
        clk, sr, ce = prefix+"clk", prefix+"sr", prefix+"ce"
        clocks.add(clk)
        check(terminals[clk]["polarity"] == attrs["CLKMUX"] and sr in terminals and
              (ce in terminals) == (attrs["CEMUX"] != "1"), "terminal selection")
        for lane in (0,1):
            name = site+"q"+str(lane)
            reg = "REG"+str(lane)+"_"
            suffix = str(2*int(z)+lane)
            q = tile+"_q"+suffix
            if reg+"SD" not in attrs:
                check(q not in roots, "Q without register")
                continue
            check(name not in registers and q in roots, "state output")
            values = {k:attrs[k] for k in ("CLKMUX","SRMUX","CEMUX","SRMODE")}
            values.update(SD=attrs[reg+"SD"], REGSET=attrs[reg+"REGSET"])
            book = fields(tile,z,lane,locate,source,fx)
            adjust(site, incoming, book, ce in terminals, learning)
            mi = prefix+"mi["+str(lane)+"]"
            f, wide = tile+"_f"+suffix, tile+"_fx"+suffix
            if values["SD"] != "MI":
                check(logic[name]["output"] == (wide if values["SD"]=="FX" else f), "logic driver")
            elif mi not in terminals:
                floating.append(name)
            reset = book["SRMUX"]
            if reset["SR"] == reset["0"]:
                row = terminals[sr]
                check(row["steps"][0]["alias"] == tile+"_n2end3" and z=="1", "unknown reset alias")
                point = reset["SR"][0][0] + close_offset
                shared[point] = row["sink"]
                for mode, word in reset.items():
                    word.append([point,int(mode=="0")])
            registers[name] = dict(q=q, clk=clk, sr=sr, ce=ce if ce in terminals else None,
                                   mi=mi if mi in terminals else None, f=f, fx=wide if "FX" in book["SD"] else None,
                                   fields=book)
            selected[name] = values
            assignments = writes[q] = []
            for key,choice in values.items():
                word = book[key][choice]
                if key=="CLKMUX":
                    check(word == [polarities[terminals[clk]["sink"]]], "clock ownership")
                    continue
                word = [[p,v] for p,v in word if not (key=="SRMUX" and p in shared)]
                owner = name if key in ("SD","REGSET") else site
                for p,v in word:
                    check(owners.setdefault(p,(owner,key,v)) == (owner,key,v), "state field overlap")
                assignments.extend(word)
    check(len(clocks) == 46 and len(registers) == 72, "state inventory")
    check(floating == ["x35y23z1q0"], "unconnected MI")
    check(len(shared)==1 and owners.keys().isdisjoint(shared), "reset ownership")
    save("shared", shared)
    save("book",dict(schema=1, target=ledger["target"], registers=registers,pad=pad))
    save("extra",dict(sites=writes))
    save("choices",selected)
    print(json.dumps(dict(access_review=reviewed, slices=len(clocks), states=len(registers), positions=len(owners),
                          requests=sum(map(len,writes.values())), floating=len(floating),
                          modes={key:Counter(selected[k][key] for k in registers) for key in values}),indent=2))


if __name__ == "__main__":
    main()
