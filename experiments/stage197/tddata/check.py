"""Audit only the three self-authored LUT controls and aggregate package facts."""
import json
from pathlib import Path
import re

if not __package__:
    from frames import check
    import readback as control


def pads(text):
    check('import_device eagle_s20.db -package EG4S20NG88 -speed NA' in text and
          'Package qfn88' in text, "package")
    table = re.findall(r"^RUN-1001 :\s+\d+\s+\|\s+([ps]\d+)\s+\|\s+(\w+)\s+\|\s+fio\s+\|\s+(\d+)\s+\|\s+(\d+)", text, re.M)
    wires = {key: (site, int(ext)) for key, site, _, ext in table if key.startswith("p")}
    check(len(wires) == 66 and len(table) == len(set(t[1] for t in table)) == 121, "pad counts")
    for pin, bank in [(23,3),(34,3),(50,5),(52,5),(54,5)]:
        check(wires[f"p{pin}"][1] == bank, f"bank {pin}")
    clocks = re.findall(r"^RUN-1001 :\s+0\s+\|\s+(\w+)\s+\|\s+P(\d+)\s+\|\s+(\w+)",text,re.M)
    for site, number, role in clocks:
        check(wires["p"+number][0] == site, "clock site")
    check((wires["p34"][0],"34","gclkiob_5") in clocks, "oscillator")
    return wires


def parse(text, init, names, *, tile_name="x1y56", offset="0", local=True):
    check(text.count("Pnl Version: 2.0") == 1 and "package EG4S20NG88;" in text, "version")
    header, *blocks = text.split("\n\tnet ")
    check(header.count("INIT_LUT0="+init) == 1, "initial value")
    check(f"location {tile_name}_{offset};" in header.split("\tinstance element\n")[1].split("\n\t}")[0], "location")
    assigned = re.findall(r"^\s+(?:input|output) (\w) (\w+) (\w+);$", header, re.M)
    check(len(assigned)==5, "interface")
    expected = {}
    for pin, location, site in assigned:
        number = dict(a=2,b=3,c=4,d=5,y=10)[pin]
        check(site == names[f"p{number}"][0], "package pin")
        tile, pad = location.split("_")
        expected[pin] = f"{tile}.pad[{pad}]"
    nets = {}
    for block in blocks:
        name = block.splitlines()[0].strip()
        check(name not in nets, "duplicate net")
        path = block.split("\n\t\troute\n\t\t{\n")[1].split("\n\t\t}")[0]
        entries = re.findall(r"^\s*([^,\s]+),([^;\s]+);$",path,re.M)
        check(len(entries)==len(path.splitlines()), "route syntax")
        nets[name] = entries
    counts = {f"{pin}_dup_1": n for pin,n in zip("abcdy",[6,5,5,4,8],strict=True)}
    counts["_al_n0"] = 17
    check(nets.keys()==counts.keys() and all(nets.values()), "net set")
    if local:
        check({k:len(v) for k,v in nets.items()} == counts, "route counts")
    site = f"{tile_name}.slice[{offset}]"
    for pin in "abcdy":
        lines = nets[pin+"_dup_1"]
        head = site+".f[0]" if pin=="y" else expected[pin]+".di"
        last = expected[pin]+".do[0]" if pin=="y" else f"{site}.{pin}[0]"
        check((lines[0][0],lines[-1][1]) == (head,last), "endpoint "+pin)
    return nets, header[header.index("Pnl Version:"):].replace("INIT_LUT0="+init,"INIT_LUT0")


def audit():
    package = Path("/package/td.log").read_text(errors="replace")
    wires = pads(package)
    primary, original, changes = None, None, []
    for name in ("first","single","restore"):
        root = Path("/samples")/name
        check(json.loads((root/"sample.json").read_text())["steps"][0]["exit_code"]==0, "TD exit")
        init = control.truth(control.FUNCTIONS[name])
        raw = (root/"td/design.bit").read_bytes()
        frames = control.payload(raw)
        text = (root/"td/design.pnl").read_text()
        nets, objects = parse(text,init,wires)
        view = control.hardware(root,init)
        if name == "first":
            original, primary = frames, (nets,objects,view)
            baseline, binary = text, raw
        check((nets,objects,view)==primary, "identity "+name)
        changes.append(sum(mask.bit_count() for mask in control.delta(frames,original).values()))
    check(changes == [0,1,0], "frame changes")
    init = control.truth(control.FIRST)
    def recover(source):
        nets, objects = parse(source,init,wires)
        check(nets==primary[0], "edge identities")
        check(objects==primary[1], "other attributes")
    a,b = [primary[0][n+"_dup_1"][0][0] for n in "ab"]
    crossed = baseline.replace(a,"SENTINEL").replace(b,a).replace("SENTINEL",b)
    ground = ",".join(primary[0]["_al_n0"][0])+";"
    bad = "\n".join(row for row in baseline.splitlines() if ground not in row)
    x,y = [pair[1] for pair in primary[0]["a_dup_1"][1:3]]
    swapped = baseline.replace(","+x+";",",SENTINEL;").replace(","+y+";",","+x+";").replace(",SENTINEL;",","+y+";")
    offset = binary.index(b"\n\n")+2+154+1258*496+2
    broken = bytearray(binary)
    broken[offset] ^= 1
    rejected = [
        control.reject("package",pads,package.replace("EG4S20NG88","EG4A20NG88")),
        control.reject("oscillator",pads,package.replace("gclkiob_5","spare")),
        control.reject("endpoint a",recover,crossed),
        control.reject("route counts",recover,bad),
        control.reject("edge identities",recover,swapped),
        control.reject("location",recover,baseline.replace("x1y56_0;","x1y56_1;")),
        control.reject("frame 1258 CRC",control.payload,bytes(broken)),
    ]
    recover(baseline)
    check(control.payload(binary)==original, "restore")
    return dict(pads=len(wires), nets=len(primary[0]), route_records=sum(map(len,primary[0].values())),
                exact_pnl=True,bitgen_pips=32,changes=changes,rejected=rejected,restored=True)


def calibration():
    wires = pads(Path("/package/td.log").read_text(errors="replace"))
    def load(case, rows, folder="/planes"):
        root = Path(folder)/case
        check(json.loads((root/"sample.json").read_text())["steps"][0]["exit_code"]==0,"TD exit")
        init = control.truth(rows)
        view = parse((root/"td/design.pnl").read_text(),init,wires), control.hardware(root,init)
        return view, control.payload((root/"td/design.bit").read_bytes())

    reference, base = load("first",control.FIRST)
    def values(case, rows, folder="/planes"):
        view, blocks = load(case,rows,folder)
        check(reference==view, "wiring or property mismatch "+case)
        return blocks

    def changed(blocks):
        changes = set()
        for frame, mask in control.delta(blocks,base).items():
            while mask:
                low = mask & -mask
                changes.add((frame,low.bit_length()-1))
                mask ^= low
        return changes

    def level(blocks,key):
        frame,bit=key
        return (blocks[frame][-1-bit//8] >> (bit%8)) & 1

    masks = {}
    for k,mask in enumerate((1,2,12,8,16)):
        rows = {i for i in range(16) if ((i+1)&mask).bit_count()%2}
        moves = changed(values(f"plane{k}",control.FIRST ^ rows))
        check(len(moves)==len(rows),"plane size")
        for key in moves:
            masks[key] = masks.get(key,0) | (1<<k)

    def index(tags):
        check(len(tags)==16, "changed positions")
        ordered = {}
        for key, encoded in tags.items():
            label = encoded ^ ((encoded & 8)>>1)
            check(1<=label<=16, "tag range")
            check(label-1 not in ordered, "duplicate tag")
            ordered[label-1] = key
        return [ordered[i] for i in range(16)]

    locations = index(masks)
    inverted = [level(base,key) ^ int(i in control.FIRST) for i,key in enumerate(locations)]
    return locations, inverted, values, changed, level, index, masks


def planes():
    locations, inverted, values, changed, level, index, masks = calibration()
    def verify(blocks, rows, positions, polarity):
        recovered = {i for i,key in enumerate(positions) if level(blocks,key) ^ polarity[i]}
        check(recovered==rows, "truth readback")
        predicted = {positions[i] for i in rows ^ control.FIRST}
        check(predicted==changed(blocks),"unexplained change")
        return len(predicted)

    held = {}
    single = control.FUNCTIONS["single"]
    sample = values("single",single,"/samples")
    held["single"] = verify(sample,single,locations,inverted)
    for i, table in enumerate((0xa6c5,0x3f65,0xdc10,0x62d9,0xc271,0x83b2,0xf0a7),1):
        name = f"v{i}"
        rows = {bit for bit in range(16) if (table>>bit)&1}
        held[name] = verify(values(name,rows),rows,locations,inverted)
    swapped = locations.copy()
    swapped[10],swapped[9] = swapped[9],swapped[10]
    wrong = inverted.copy()
    wrong[0] ^= 1
    duplicate = masks.copy()
    duplicate[locations[0]]=duplicate[locations[1]]
    rejected = [
        control.reject("duplicate tag",index,duplicate),
        control.reject("truth readback",verify,sample,single,swapped,inverted),
        control.reject("truth readback",verify,sample,single,locations,wrong),
    ]
    check(verify(values("restore",control.FIRST),control.FIRST,locations,inverted)==0,"rollback")
    return dict(positions=len(locations),distinct_frames=len({k[0] for k in locations}),
                inverted=sum(inverted),held_out_bit_changes=held,
                rejected=rejected,unexplained_changes=0,restored=True)


def main():
    import argparse
    import os
    import subprocess
    from ...evidence_output import save_report
    from ..td.__main__ import BOX
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--planes", type=Path)
    for name in ("out","package","samples"):
        parser.add_argument("--"+name,type=Path,required=True)
    args=parser.parse_args()
    os.umask(0o077)
    args.out.mkdir()
    here=Path(__file__).resolve()
    src=here.parent.parent
    mounts=["--ro-bind",here,"/check.py","--ro-bind",src/"tdtruth/readback.py","/readback.py",
            "--ro-bind",src/"td/frames.py","/frames.py","--ro-bind",args.samples.resolve(),"/samples",
            "--ro-bind",args.package.resolve(),"/package","--ro-bind","/usr","/usr",
            "--symlink","usr/bin","/bin","--symlink","usr/lib","/lib",
            "--symlink","usr/lib64","/lib64","--chdir","/tmp"]
    if args.planes:
        mounts.extend(["--ro-bind",args.planes.resolve(strict=True),"/planes"])
    run=subprocess.run([*BOX,*mounts,"/usr/bin/python3","-SB","/check.py"],stdin=subprocess.DEVNULL,
                       capture_output=True,text=True,timeout=120,env={"PATH":"/usr/bin:/bin"})
    save_report(args.out/"report.json",run.stdout)
    save_report(args.out/"diagnostics.log",run.stderr)
    return run.returncode


if __name__=="__main__":
    if __package__:
        raise SystemExit(main())
    if __file__!="/check.py":
        raise SystemExit("run python3 -B -m experiments.stage197.tddata.check")
    result=audit()
    if Path("/planes").exists():
        result["labels"]=planes()
    print(json.dumps(result,indent=2))
