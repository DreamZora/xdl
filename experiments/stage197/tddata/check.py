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


def parse(text, init, names):
    check(text.count("Pnl Version: 2.0") == 1 and "package EG4S20NG88;" in text, "version")
    header, *blocks = text.split("\n\tnet ")
    check(header.count("INIT_LUT0="+init) == 1, "initial value")
    check("location x1y56_0;" in header, "location")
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
    check({k:len(v) for k,v in nets.items()} == counts, "route counts")
    for pin in "abcdy":
        lines = nets[pin+"_dup_1"]
        head = "x1y56.slice[0].f[0]" if pin=="y" else expected[pin]+".di"
        last = expected[pin]+".do[0]" if pin=="y" else f"x1y56.slice[0].{pin}[0]"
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


def main():
    import argparse
    import os
    import subprocess
    from ...evidence_output import save_report
    from ..td.__main__ import BOX
    parser = argparse.ArgumentParser(description=__doc__)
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
    print(json.dumps(audit(),indent=2))
