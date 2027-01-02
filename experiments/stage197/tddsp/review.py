"""Check only explicit pad, product and enabled FF cones in this experiment."""
from itertools import product
from pathlib import Path
import json
import re

from fixtures import pins, CASES
from frames import check
from control import payload


def parse(text):
    cells = {}
    for cell in re.split(r"^  (?=(?:EG_PHY_|AL_MAP_))",text,flags=re.M)[1:]:
        kind = cell.split()[0]
        if kind == "EG_PHY_CONFIG":
            continue
        attr = dict(re.findall(r'\.(\w+)\("(\w+)"\)',cell.split(");")[0]))
        desc = re.sub(r"//[^\n]+", "",cell.split(");")[0]+")")
        body = desc.split("))\n",1)[-1]
        if "#(" not in cell:
            body = desc[len(kind):]
        inst = body.split("(",1)[0].strip().lstrip("\\")
        ports = {}
        for key,val in re.findall(r"\.(\w+)\(([^)]+)\)",body):
            ports[key] = [s.strip().lstrip("\\") for s in val.strip("{}").split(",")][::-1]
        check(inst not in cells, "duplicate instance")
        cells[inst] = kind, attr, ports
    return cells


def check_pnl(pnl, cells, width):
    check("package EG4S20NG88;" in pnl and "part eagle_s20;" in pnl,"part")
    db = {x.splitlines()[0]:x.split("\n\t}")[0] for x in pnl.split("\n\tinstance ")[1:]}
    nets = {}
    for net in pnl.split("\n\tnet ")[1:]:
        name = net.splitlines()[0]
        for inst,pin in re.findall(r"^\s+([^\s,]+), ([^,]+), \[\d+,\d+\] ;",net,re.M):
            check((inst,pin) not in nets, "PNL duplicate pin")
            nets[inst,pin] = name
    sites = set()
    for inst,(kind, attrs, ports) in cells.items():
        if kind != "EG_PHY_MULT18":
            continue
        entry = db[inst]
        check("model mult18;" in entry and "MODE:MULT"+str(width)+"X"+str(width)+"C" in entry, "DSP mode")
        for key in ("INPUTREGA","INPUTREGB","OUTPUTREG","SIGNEDAMUX","SIGNEDBMUX"):
            check(f"{key}:{attrs[key]}\n" in entry, "PNL control")
        site, = re.findall(r"location (x\d+y\d+_\d+);",entry)
        check(site not in sites,"two DSPs at one site")
        sites.add(site)
        for pin in "abp":
            for i,net in enumerate(ports[pin]):
                if not net.startswith("open_n"):
                    check(nets[inst,f"{pin}[{i}]"]==net,"PNL endpoint")
    return len(sites)


def endpoints(cells, name):
    signs, mode = CASES[name]
    direct = name.startswith(("raw_", "full_"))
    glob = name.startswith("global_")
    binding = pins(mode)
    pads, driven, seq, inputs, dsp = {}, {}, {}, {}, {}
    wires = {"clk":"global_clk" if glob else "clk_dup_1"}
    buffered = False
    for inst,(kind,attrs,ports) in cells.items():
        if kind == "EG_PHY_PAD":
            read = attrs["MODE"]=="IN"
            pad = ports["ipad" if read else "opad"][0]
            check(attrs["LOCATION"] == "P"+str(binding[pad]) and attrs["IOTYPE"]=="LVCMOS33","pad")
            check(pad not in pads and read == (pad[0]!="q"),"pad direction")
            padnet = ports["di" if read else "do"][0]
            pads[pad] = padnet
            if read:
                inputs[padnet] = pad
        elif kind == "EG_PHY_GCLK":
            check(ports == dict(clki=["clk_dup_1"], clko=["global_clk"]), "buffer")
            buffered = True
        elif kind in ("AL_MAP_SEQ","EG_PHY_MSLICE","EG_PHY_LSLICE"):
            check(attrs["CLKMUX"]=="CLK" and attrs["DFFMODE"]=="FF" and attrs["SRMUX"]=="0","register kind")
            for i,q in enumerate(ports["q"]):
                if q.startswith("open_n"):
                    continue
                pin = "d" if kind=="AL_MAP_SEQ" else "mi"
                if pin=="mi":
                    check(attrs[f"REG{i}_SD"]=="MI","FF source")
                check(q not in seq and ports["clk"]==[wires["clk"]], "FF clock")
                seq[q] = (ports[pin][i],attrs["CEMUX"],ports["ce"][0])
        else:
            check(kind=="EG_PHY_MULT18","extra logic")
            dsp[inst] = attrs,ports
    check(buffered==glob and pads.keys()==binding.keys() and len(set(pads.values()))==len(binding),"pad set")
    wide = signs.startswith(("wide","full_"))
    width = 18 if wide else 9
    split = signs in ("su","us")
    check(len(dsp)==1+int(split),"DSP count")
    selected = {}
    for inst,(attrs,ports) in dsp.items():
        check(attrs["MODE"]==f"MULT{width}X{width}C","width")
        check(attrs["INPUTREGA"]==attrs["INPUTREGB"]=="DISABLE","input pipeline")
        if direct:
            check(attrs["SOURCEAMUX"]==attrs["SOURCEBMUX"]=="1","local input")
        if mode=="both":
            check(attrs["OUTPUTREG"]=="ENABLE" and attrs["CEPDMUX"]==attrs["CLKMUX"]=="SIG"
                  and attrs["RSTPDNMUX"]=="1" and ports["clk"]==[wires["clk"]]
                  and ports["cepd"]==[pads["en"]], "DSP output control")
        else:
            check(attrs["OUTPUTREG"]=="DISABLE","extra stage")
        check([len(ports[p]) for p in "abp"]==[18,18,36], "port widths")
        w = 9 if split else 18
        offset = 9 if inst=="right_syn_2" else 0
        for p,keys in (("a","xy"),("b","bb")):
            for i,a in enumerate(ports[p]):
                if i < w:
                    check(inputs[a]==f"{keys[(i+offset)//9]}[{i%9}]","multiplier input")
                else:
                    check(a.startswith("open_n"),"unused upper half")
        for i,net in enumerate(ports["p"]):
            if i < w*2:
                check(net not in driven,"duplicated output")
                driven[net] = i+2*offset
            else:
                check(net.startswith("open_n"),"unused product")
        for lane in range(offset//9,(offset+w)//9):
            selected[lane] = attrs["SIGNEDAMUX"]+attrs["SIGNEDBMUX"]
    check(len(driven)==36,"product width")
    check(len(seq)==dict(none=0,both=0,first=18,opposite=36)[mode],"external registers")
    for i in range(36):
        net = pads[f"q[{i}]"]
        if mode=="opposite" or (mode=="first" and i<18):
            net,ce,enable = seq[net]
            check(ce==("CE" if i<18 else "INV") and enable==pads["en"],"FF enable")
        check(driven.get(net)==i,"output path")
    return width, [selected[i] for i in range(2)], mode


def delays(sdf, cells, wide, split, registered):
    check("(TIMESCALE 1ps)" in sdf, "time unit")
    blocks = {}
    for block in sdf.replace("\\","").split('(CELLTYPE "')[1:]:
        inst = re.search(r"\(INSTANCE ([^)]*)\)",block)[1]
        blocks[inst] = block
    arcs = 0
    external = 0
    for inst,(kind,attrs,ports) in cells.items():
        if kind == "EG_PHY_MULT18":
            block = blocks[inst]
            if registered:
                clk = re.findall(r"\(IOPATH \(posedge clk\) p\[(\d+)\] \(711:933:933\)\)",block)
                checks = re.findall(r"SETUPHOLD ([ab]\[\d+\]) \(posedge clk\) \(3663:3663:3663\) \(-3106:-3106:-3106\)",block)
                check(set(map(int,clk))==set(range(36)) and len(clk)==36,"clock to product")
                check(set(checks)=={f"{p}[{i}]" for p in "ab" for i in range(18)}
                      and "(SETUPHOLD cepd (posedge clk) (100:100:100) (100:100:100))" in block
                      and block.count("(SETUPHOLD")==37,"setup/hold")
                arcs += len(clk)
            else:
                actual = [(p,int(i),int(j)) for p,i,j in re.findall(
                    r"IOPATH ([ab])\[(\d+)\] p\[(\d+)\] \(3206:3563:3563\)",block)]
                expected = {(p,i,j) for p in "ab" for i in range(9 if split else 18)
                            for j in range(18 if split else 36)
                            if j>=i and (wide or i//9==j//18)}
                check(set(actual)==expected and len(actual)==len(expected)==block.count("(IOPATH"),"DSP arcs")
                arcs += len(actual)
        elif kind in ("EG_PHY_MSLICE","EG_PHY_LSLICE"):
            block = blocks[inst]
            for i,net in enumerate(ports["q"]):
                if not net.startswith("open_n"):
                    check(f"(IOPATH (posedge clk) q[{i}] " in block and
                          f"(SETUPHOLD mi[{i}] (posedge clk)" in block and
                          "(SETUPHOLD ce (posedge clk)" in block, "external register capture")
                    external += 1
    return arcs, external


def sample(root, name):
    sample = Path(root)/name
    work = sample/"td"
    check(json.loads((sample/"sample.json").read_text())["steps"][0]["exit_code"]==0,"process")
    log = (sample/"td.log").read_text(errors="replace")
    for line in ("Build number = 6.2.3.218141","import_device eagle_s20.db -package EG4S20NG88 -speed NA",
                 "set_param place seed 1","set_param flow thread 1"):
        check(line in log, "version or target")
    warnings = re.findall(r"^.*(?:WARNING|ERROR):.*$",log,re.M)
    check((len(warnings)==1 and "RTCLK-5079" in warnings[0]) if name=="pair" else not warnings,
          "diagnostics")
    frames = payload((work/"design.bit").read_bytes())
    pnl = (work/"design.pnl").read_text()
    sdf = (work/"route.sdf").read_text()
    captures = []
    for stage in ("gate","route"):
        area = (work/(stage+".area")).read_text()
        used = {k:int(v) for k,v in re.findall(r"^#(\w+)\s+(\d+)",area,re.M)}
        cells = parse((work/(stage+".v")).read_text())
        desc = endpoints(cells,name)
        captures.append(desc)
        check(used["pad"]==len(pins(desc[2])) and used["lut"]==0 and used["dsp"]==1+int(desc[1][0]!=desc[1][1]),"counts")
    check(captures[0]==captures[1],"gate vs route")
    width, signs, mode = desc
    units = check_pnl(pnl,cells,width)
    arcs,regs = delays(sdf,cells,width==18,units==2,mode=="both")
    check(regs==used["reg"] and used["gclk"]==int(name.startswith("global_") or mode in ("first","opposite")),"control resources")
    return dict(width=width,signs=signs, mode=mode, dsp=units, pads=used["pad"], ff=regs,
                wiring=interconnect(sdf,cells),
                global_clock=used["gclk"], dsp_iopath=arcs, local_clock_warning=bool(warnings)), frames, pnl, sdf, cells


def compute(width, signs, x, y, b):
    result = 0
    for n in range(18//width):
        a = (x + (y<<9)) >> (n*width)
        operand = (b*513) >> (n*width)
        def number(word,signed):
            low = word & ((1<<width)-1)
            return low - ((signed=="1" and low>>(width-1)) << width)
        result |= (number(a,signs[n][0])*number(operand,signs[n][1]) & ((1<<(2*width))-1)) << (n*2*width)
    return result


def trace(name, binding):
    source = Path("/prepared/native")/name.removeprefix("global_")
    results = list(map(json.loads,(source/"sim.jsonl").read_text().splitlines()))
    final = results.pop()
    state = dict(left=None,right=None)
    mode = binding["mode"]
    rows = 0
    for i,(x,y,b) in enumerate(product((511,256,2,0,1,255,257,510),repeat=3)):
        value = compute(binding["width"], binding["signs"],x,y,b)
        if mode=="none":
            check(results[i]["after"]=={"q":value}, "combination")
            rows += 1
        else:
            if mode=="first":
                state["right"] = value>>18
            check(results[2*i]["after"]==state,"before edge")
            enabled = i%3 != 1
            if enabled:
                state["left"] = value & 262143
            if enabled != (mode=="opposite"):
                state["right"] = value>>18
            check(results[2*i+1]["after"]==state,"after edge")
            rows += 2
    check(len(results)==rows and final["status"]=="ok" and final["engine"]=="interpreter","native trace")
    return rows


def interconnect(sdf, cells):
    drivers = {}
    receivers = {}
    required = set()
    for inst,(kind,_,ports) in cells.items():
        for port, values in ports.items():
            for i, signal in enumerate(values):
                if signal.startswith(("open_n", "18'b")):
                    continue
                target = inst+"/"+port+(f"[{i}]" if len(values)>1 else "")
                if port == "ipad":
                    required.add((signal,target))
                elif port == "opad":
                    required.add((target,signal))
                elif port in ("q","p","di","clko"):
                    check(signal not in drivers,"multiply driven signal")
                    drivers[signal] = target
                else:
                    check(target not in receivers,"duplicate pin")
                    receivers[target] = signal
    required.update((drivers[signal],target) for target,signal in receivers.items())
    arcs = re.findall(r"\(INTERCONNECT (\S+) (\S+) \((\d+):(\d+):(\d+)\)\)",sdf.replace("\\",""))
    check({(d,t) for d,t,*_ in arcs}==required and len(required)==len(arcs)==sdf.count("(INTERCONNECT"),
          "routed links")
    check(all(int(lo)<=int(mid)<=int(hi) for _,_,lo,mid,hi in arcs),"timing columns")
    clocks = {int(hi) for d,t,_,_,hi in arcs if t.endswith("/clk")}
    return dict(links=len(arcs), clock_net_max_ps=sorted(clocks),
                product_outputs=sum("/p[" in d for d,t in required))
