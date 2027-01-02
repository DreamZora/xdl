"""Compare selection-only changes; never treat a missing timing arc as a path."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path
import re
import sys

if not __package__:
    from frames import check
    from readback import payload, reject
    from reader import changed


def level(image, address):
    frame, offset = divmod(address, 3904)
    return image[frame][offset//8] >> (7-offset%8) & 1


def capture(tile, z, name):
    root = Path("/samples")/f"z{z}"/name
    check(json.loads((root/"sample.json").read_bytes())["steps"][0]["exit_code"] == 0, "TD exit")
    text = (root/"td.log").read_text(errors="replace")
    check("Build number = 6.2.3.218141" in text and not re.search("error:|warning:", text, re.I), "tool")
    check("0 mslices, 2 lslices, 9 pads" in text, "pair preserved")
    td = root/"td"
    area = (td/"route.area").read_text()
    pads = re.findall(r"^\s*(\w+)\s+(INPUT|OUTPUT)\s+P(\d+)\s+LVCMOS33\s", area, re.M)
    check(sorted(pads) == [(p,"INPUT",str(i)) for p,i in zip("abcdefg", (2,3,4,5,11,12,13))]
          + [("other","OUTPUT","14"),("y","OUTPUT","10")], "pads")
    direct = name == "control"
    wanted = "FUNC7" if name in ("cascade", "restore") else "LUTG"
    lane = int(not direct)
    pnl = (td/"design.pnl").read_text()
    pnl = pnl[pnl.index("Pnl Version:"):]
    local, remote = ("left","right") if z == 2 else ("right","left")
    for instance, role, mode in ((local,z,wanted), (remote,5-z,"LUTG")):
        body = pnl.split("\tinstance "+instance+"\n")[1].split("\n\t}")[0]
        check(f"location {tile}_{role};" in body and "model lslice;" in body,
              "instance and location")
        check("MODE:LOGIC" in body and "LSFXMUX0:FUNC6" in body and
              f"LSFXMUX1:{mode}" in body, "selected mode")
    for pin, endpoint in (("g",f"{z}].mi[1]"),("y",f"{z}].fx[{lane}]"),("other",f"{5-z}].fx[0]")):
        net = pnl.split("\tnet "+pin+"_dup_1\n")[1].split("\n\t}")[0]
        check(f"{tile}.slice[{endpoint}" in net, "endpoint "+pin)
    for phase in ("gate", "route"):
        netlist = (td/(phase+".v")).read_text()
        check(netlist.count("EG_PHY_LSLICE #(") == 2 and
              netlist.count('.LSFXMUX1("FUNC7")') == int(wanted=="FUNC7"), "netlist control")
        check(".mi({g_dup_1,f_dup_1})" in netlist and ".mi({1'b0,f_dup_1})" in netlist,
              "selector inputs")
        check(netlist.count(".fx({") == 2 and
              re.search(r"\.fx\(\{" + ("y_dup_1,open_n\\d+" if lane else "open_n\\d+,y_dup_1") + r"\}\)", netlist),
              "FX outlet")
    sdf = re.sub(r"^\s*\(DATE [^\n]+$", "", (td/"route.sdf").read_text(), flags=re.M)
    check((sdf.count("INTERCONNECT"),sdf.count("IOPATH")) == ((33,31) if direct else (21,20)),
          "timing entries")
    check(f"INTERCONNECT {remote}/fx[0] other_syn_2/do[0]" in sdf and
          (f"INTERCONNECT {local}/fx[{lane}] y_syn_2/do[0]" in sdf) == direct, "output coverage")
    check(("IOPATH mi[1] fx[1]" not in sdf) and sdf.count("IOPATH mi[0] fx[0]") == (2 if direct else 1),
          "selector arcs")
    return payload((td/"design.bit").read_bytes()), pnl.replace("LSFXMUX1:FUNC7","LSFXMUX1:LUTG"), sdf


def audit():
    train = sys.argv[1] == "train"
    tile = "x3y54" if train else "x38y4"
    shifts = json.loads(Path("/shift.json").read_text())
    fields = json.loads(Path("/fields.json").read_text())
    m0 = json.loads(Path("/prediction.json").read_text())["rows"][tile+"z0"]
    m1pair = [payload(Path("/m1",case,"td/design.bit").read_bytes()) for case in ("first","inverse")]
    known = {a+shifts[tile] for rows in fields.values() for a in rows}
    known.update(m0)
    known.update(a+shifts[tile] for a in changed(*m1pair))
    check(len(known)==192, "known fields")
    entries = {} if train else json.loads(Path("/proposed.json").read_text())
    report = {}
    failures = []
    for z in (2,3):
        key = f"z{z}"
        images = {}
        for name in ("cascade","control","same","restore"):
            raw, pnl, sdf = capture(tile,z,name)
            images[name] = raw
            if name == "cascade":
                scope = pnl, sdf
            elif name != "control":
                check((pnl,sdf) == scope, "changed route or SDF")
        diff = changed(images["cascade"],images["same"])
        direct = changed(images["cascade"],images["control"])
        check(len(diff)==1 and len(direct)>1, "selection and outlet")
        check(not known.intersection(diff | direct), "overlap with a table")
        check(images["cascade"]==images["restore"], "rollback")
        address, = diff
        positive = level(images["cascade"],address)
        if train:
            entries[key] = [address+shifts["x38y4"]-shifts[tile],positive]
        else:
            def exact(changes):
                check(changes == {entries[key][0]}, "wrong selection field")
            failures += [reject("wrong selection field",exact,{entries[f"z{5-z}"][0]}),
                         reject("wrong selection field",exact,direct),
                         reject("wrong selection field",exact,set())]
            exact(diff)
            check(positive==entries[key][1], "different direction")
        report[key] = dict(selector=len(diff), changed_outlet=len(direct), restore=0,
                           same_pnl_except_mode=True, same_sdf=True, remote_dependency="not_verified")
    check(entries["z2"][0] != entries["z3"][0], "aliased selectors")
    if train:
        with Path("/proposal/proposed.json").open("x") as f:
            json.dump(entries,f)
    return dict(role=sys.argv[1], sites=report, rejected=failures,
                fx1=dict(interconnect=21,iopath=20), fx0=dict(interconnect=33,iopath=31))


def main():
    from ...evidence_output import save_report
    from ..tdpins.compare import run
    cli = ArgumentParser(description=__doc__)
    for name in ("samples","prepared","predictions","training","out"):
        cli.add_argument("--"+name,type=Path,required=True)
    cli.add_argument("--proposal",type=Path)
    args = cli.parse_args()
    os.umask(0o077)
    out = args.out.resolve()
    out.mkdir()
    here = Path(__file__).resolve().parent
    reader = ["--ro-bind","/usr","/usr","--symlink","usr/bin","/bin",
              "--symlink","usr/lib","/lib","--symlink","usr/lib64","/lib64","--chdir","/tmp"]
    for src, name in ((here/"cascade_check.py","cascade_check.py"), (here/"reader.py","reader.py"),
                      (here/"fixtures.py","fixtures.py"), (here.parent/"tdtruth/readback.py","readback.py"),
                      (here.parent/"tddata/compare.py","projection.py"), (here.parent/"tddata/check.py","check.py"),
                      (here.parent/"td/frames.py","frames.py"), (args.prepared/"fields.json","fields.json"),
                      (args.prepared/"model/shift.json","shift.json"),(args.training/"x1y56z1","m1"),
                      (args.predictions/"prediction.json","prediction.json"),(args.samples,"samples")):
        reader.extend(["--ro-bind",src.resolve(strict=True),"/"+name])
    if args.proposal:
        reader.extend(["--ro-bind",args.proposal.resolve()/"proposed.json","/proposed.json"])
    else:
        reader.extend(["--bind",out,"/proposal"])
    command = "verify" if args.proposal else "train"
    proc = run([*reader,"/usr/bin/python3","-SB","/cascade_check.py",command],out/"verify.log")
    save_report(out/"report.json",proc.stdout)
    return proc.returncode


if __name__=="__main__":
    if __package__:
        raise SystemExit(main())
    print(json.dumps(audit(),indent=2))
