"""Check declared control fields and both implementations of a behavioral pair."""
from collections import Counter
from itertools import product
import json
from pathlib import Path
import re

from fixtures import INFER
from frames import check, parse
from reader import controls, state, predictor, reference, ROLES, START, PINS, payload, reject
from workloads import expression, truth


def attributes(block):
    return dict(re.findall(r"^\s*\.(\w+)\(\"(\w+)\"\)", block, re.M))


def net(block, key):
    value, = re.findall(r"^\s*\."+key+r"\(([^)]+)\)",block,re.M)
    return value.strip()


def lane(block, key, index):
    return net(block, key).strip("{}").split(",")[1-index]


def slices(text):
    result = {}
    for raw in text.split("\n\tinstance ")[1:]:
        body = raw.split("\n\t}")[0]
        if not re.search(r"model [ml]slice;",body):
            continue
        (tile, z), = re.findall(r"location (x\d+y\d+)_([0-3]);",body)
        site = tile+"z"+z
        check(site not in result, "duplicate slice")
        result[site] = dict(re.findall(r"^\s+(\w+)[:=](.+)$",body,re.M))
    return result


def check_controls(sites, locate, fields, image):
    matched, excluded, failed = Counter(), Counter(), Counter()
    for name, params in sites.items():
        shift = locate(name[:-1]+"0")[0] - locate(START+"z0")[0]
        for (key, choices), (pos, baseline) in zip(ROLES.items(), fields[name[-1]], strict=True):
            if params.get(key) not in choices:
                excluded[key] += 1
                continue
            value = state(image,pos+shift) ^ baseline
            if choices[value] == params[key]:
                matched[key] += 1
            else:
                failed[key] += 1
    return dict(matched=matched,excluded=excluded,failed=failed)


def serial(text, prefix):
    blocks = text.split("  "+prefix+" #(")[1:]
    return [b.split(");",1)[0] for b in blocks]


def data_path(values, mask, logical):
    # Exhaust all settings of D, control pins, old Q and any unconnected
    # LUT pin. A non-resettable feedback mux is not an asynchronous reset.
    for a,b,c,d in product(range(2),repeat=4):
        if mask & 2:
            enable,old,data = b,c,d
            want = data if enable != bool(mask & 8) else old
        else:
            data,enable,sr,old = a,b,c,d
            want = data if enable != bool(mask & 8) else old
            if sr != bool(mask & 4):
                want = mask >> (4+logical) & 1
        check(values >> (a + 2*b + 4*c + 8*d) & 1 == want, "logic cone")


def check_pad(text, mask):
    options = controls(mask)
    pads = serial(text, "EG_PHY_PAD")
    for i, (pin, dest) in enumerate(zip("ab",("y","yn"),strict=True)):
        block, = [p for p in pads if ".ipad("+pin+")" in p]
        out, = [p for p in pads if ".opad("+dest+")" in p]
        attrs = attributes(block)
        check(attrs["IN_DFFMODE"] == "FF" and attrs["INPCLKMUX"] == options["CLKMUX"]
              and attrs["INCEMUX"] == options["CEMUX"] and attrs["SRMODE"] == options["SRMODE"]
              and attrs["INRSTMUX"] == ("INV" if mask & 4 else "RST")
              and attrs["IN_REGSET"] == options[f"REG{i}_REGSET"], "pad attributes")
        check(net(block,"ipclk") == "global_clk" and net(block,"ce").startswith("c_dup_")
              and net(block,"rst").startswith("d_dup_") and
              net(block,"diq").strip("{}").split(",")[-1] == net(out,"do").strip("{}").split(",")[-1],
              "pad connection")


def gates(text,mask):
    sequential = serial(text,"AL_MAP_SEQ")
    logic = serial(text,"AL_MAP_LUT3" if mask & 2 else "AL_MAP_LUT4")
    check(len(sequential) == len(logic) == 2,"gate count")
    for i, pin in enumerate(("y","yn")):
        seq, = [s for s in sequential if net(s,"q").startswith(pin+"_dup_")]
        lut, = [cell for cell in logic if net(cell,"o") == net(seq,"d")]
        attrs = attributes(seq)
        check(attrs["CLKMUX"] == controls(mask)["CLKMUX"] and net(seq,"clk") == "global_clk"
              and attrs["DFFMODE"]=="FF" and attrs["CEMUX"] == "1" and attrs["SRMODE"]=="ASYNC",
              "gate FF")
        check(attrs["SRMUX"] == (controls(mask)["SRMUX"] if mask & 2 else "0"), "gate reset")
        if mask & 2:
            check(attrs["REGSET"]==controls(mask)[f"REG{i}_REGSET"] and net(seq,"sr").startswith("d_dup_"),
                  "gate reset value")
        check(net(lut,"a").startswith("ab"[i]+"_dup_") and net(lut,"b").startswith("c_dup_")
              and net(lut,"c" if mask & 2 else "d") == net(seq,"q"), "gate inputs")
        if not mask & 2:
            check(net(lut,"c").startswith("d_dup_"),"gate sync reset")
        eqn, = re.findall(r'\.EQN\("([^"]+)"\)',lut)
        word = int(net(lut,"INIT").split("'h")[1],16)
        check(word == expression(eqn) & (255 if mask & 2 else 65535), "gate equation")
        data_path(sum((word >> ((r >> 3) + (r&6)) & 1) << r for r in range(16))
                  if mask & 2 else word, mask, i)


def routed(text, pnl, mask, image, tables, locate):
    cells = serial(text,"EG_PHY_MSLICE")+serial(text,"EG_PHY_LSLICE")
    check(len(cells)==len(pnl)==(1 if mask & 2 else 2), "register packing")
    rows = 0
    outputs = set()
    for cell in cells:
        attrs = attributes(cell)
        check(attrs["SRMODE"]=="ASYNC" and attrs["CEMUX"]=="1" and
              attrs["CLKMUX"]==controls(mask)["CLKMUX"] and net(cell,"clk")=="global_clk"
              and attrs["SRMUX"]==(controls(mask)["SRMUX"] if mask & 2 else "0"), "mux controls")
        inst, = re.findall(r"^\s+\\(value_reg\[[01]\]_syn_\d+)\s+\(",cell,re.M)
        site = pnl[inst]
        for i in range(2):
            signal = lane(cell,"q",i)
            if signal.startswith("open_"):
                continue
            logical = ("y","yn").index(signal.split("_dup_")[0])
            outputs.add(logical)
            check(attrs[f"REG{i}_SD"]=="F", "FF selects function")
            if mask & 2:
                check(attrs[f"REG{i}_REGSET"]==controls(mask)[f"REG{logical}_REGSET"]
                      and net(cell,"sr").startswith("d_dup_"), "routed async reset")
                pins, names = "bcd", ("c", "q", "ab"[logical])
            else:
                pins, names = "abcd", ("ab"[logical],"c","d","q")
            for key, name in zip(pins,names,strict=True):
                source = lane(cell,key,i)
                check(source == signal if name=="q" else source.startswith(name+"_dup_"),"feedback path")
            kind = "FG" if site[-1] in "23" else "F"
            shift = locate(site[:-1]+"0")[0]-locate(START+"z0")[0]
            for letter in kind:
                pin = letter+str(i)
                offset = [p+shift for p in tables["z"+site[-1]+"_"+pin]]
                value = truth(image,offset)
                attr = "INIT_LUT"+(pin if kind=="FG" else str(i))
                check(int(net(cell,attr).split("'b")[1],2) == value,"table data")
                data_path(value,mask,logical)
                rows += 16
    check(outputs == {0,1}, "missing Q")
    return rows


def run():
    locate = predictor(reference.pads(Path("/package/td.log").read_text(errors="replace")))
    fields = json.loads(Path("/controls.json").read_text())
    data = json.loads(Path("/tables-10.json").read_text())
    for z in "01":
        data[f"z{z}_F0"] = locate(START+"z"+z)
    result = {}
    for group in ("behavior","unpacked"):
        trials = {}
        for mask in INFER:
            root = Path("/",group,str(mask))
            folder = root/"td"
            check(json.loads((root/"sample.json").read_text())["steps"][0]["exit_code"] == 0, "capture")
            log = (root/"td.log").read_text()
            warnings = re.findall(r"^([A-Z]+-\d+) WARNING:",log,re.M)
            check("41.666ns (24MHz)" in log and not re.search(r"(?:CRITICAL-WARNING|ERROR):",log)
                  and set(warnings) <= {"SYN-5123"},"diagnostics")
            image = payload((folder/"design.bit").read_bytes())
            area = (folder/"route.area").read_text()
            check(dict(re.findall(r"^\s*(\w+)\s+(?:INPUT|OUTPUT)\s+P(\d+)\s+LVCMOS33", area, re.M))
                  == PINS, "pad binding")
            regs = int(re.search(r"^#reg\s+(\d+)",area,re.M)[1])
            gate, final = [(folder/(stage+".v")).read_text() for stage in ("gate","route")]
            for rtl in (gate,final):
                check("EG_PHY_GCLK spine (" in rtl and ".clko(global_clk)" in rtl, "buffer")
            sdf = (folder/"route.sdf").read_text()
            arcs = re.findall(r"\(IOPATH \((\w+) i?p?clk\) (?:q|diq)\[\d\]",sdf)
            check(arcs == [("negedge" if mask & 1 else "posedge")]*2, "inferred edges")
            record = dict(warnings=len(warnings),slice_reg=regs, tcq=len(arcs))
            if group=="behavior":
                check(regs==0, "unexpected FF")
                for rtl in (gate,final):
                    check_pad(rtl,mask)
                record["pad_reg"]=2
            else:
                check(regs==2, "missing FF")
                gates(gate,mask)
                pnl = (folder/"design.pnl").read_text()
                by_name = {}
                for b in pnl.split("\n\tinstance ")[1:]:
                    header = b.split("\n\t}")[0]
                    if re.search("model [ml]slice;",header):
                        tile, z = re.search(r"location (x\d+y\d+)_([0-3]);",header).groups()
                        by_name[b.splitlines()[0]] = tile+"z"+z
                record["verified_rows"] = routed(final,by_name,mask,image,data,locate)
                record["controls"] = check_controls(slices(pnl), locate, fields, image)
            trials[mask] = record
        result[group] = trials
    archived = {}
    for case in json.loads(Path("/cases.json").read_text()):
        root = Path("/boards")/case
        design = case.split("/")[0]
        original = parse((Path("/history")/case).read_bytes(),design)
        check(parse((root/"td/design.bit").read_bytes(),design)==original, "archive change")
        placed = slices((root/"td/design.pnl").read_text())
        expected = json.loads((root/"sample.json").read_text())["route_input"]
        check(len(placed)==sum(expected.values()),"slice count")
        archived[case] = check_controls(placed,locate,fields,original)
    result["yadan"]=archived
    result["passed"]=all(not r["failed"] for r in archived.values()) and all(
        not r["controls"]["failed"] for r in result["unpacked"].values())
    return result
