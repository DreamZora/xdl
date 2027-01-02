"""Audit direct register pairs; never export positions or produced images."""
from collections import Counter
import json
from pathlib import Path
import re
import sys

import check as reference
from fixtures import TRAIN, TEST
from frames import check
from readback import payload, reject
from predict import differences, predictor

ROLES = dict(CLKMUX=("CLK","INV"), SRMODE=("SYNC","ASYNC"),
             SRMUX=("SR","INV"), CEMUX=("CE","INV"),
             REG0_REGSET=("RESET","SET"), REG1_REGSET=("RESET","SET"))
START = "x1y56"
TARGETS = ("x3y54", "x38y4")
PINS = dict(a="2", b="3", c="4", d="5", clk="34", y="10", yn="11")


def controls(mask):
    return {key: options[mask>>i & 1] for i, (key, options) in enumerate(ROLES.items())}


def state(image, address):
    frame, offset = divmod(address,3904)
    return image[frame][offset//8] >> (7-offset%8) & 1


def arcs(text, mask):
    check("(TIMESCALE 1ps)" in text, "units")
    edge = "negedge" if mask & 1 else "posedge"
    tcq = re.findall(r"\(IOPATH \((\w+) clk\) (q\[[01]\]) ",text)
    check(sorted(tcq) == [(edge,"q[0]"),(edge,"q[1]")], "clock edge")
    pairs = re.findall(r"\((SETUPHOLD|RECREM) (\S+) \((\w+) clk\)",text)
    expected = [("SETUPHOLD",pin,edge) for pin in ("ce","mi[0]","mi[1]")]
    expected.append(("RECREM" if mask & 2 else "SETUPHOLD","sr",edge))
    check(sorted(pairs) == sorted(expected), "control check")
    check("(INTERCONNECT clk_syn_2/di spine/clki " in text and
          "(INTERCONNECT spine/clko element/clk " in text and
          "(IOPATH clki clko " in text, "clock segments")
    return re.findall(r"\(INTERCONNECT [^\n]+", text)


def observe(out, site, mask):
    root = Path(out,site,str(mask))
    x,y,z = re.fullmatch(r"x(\d+)y(\d+)z(\d)",site).groups()
    tile = f"x{x}y{y}"
    model = "mslice" if int(z)<2 else "lslice"
    check(json.loads((root/"sample.json").read_text())["steps"][0]["exit_code"] == 0, "TD exit")
    log = (root/"td.log").read_text(errors="replace")
    check("6.2.3.218141" in log and
          'import_device eagle_s20.db -package EG4S20NG88 -speed NA"' in log and
          'set_param place seed 1"' in log and 'set_param flow thread 1"' in log and
          "41.666ns (24MHz)" in log and "WARNING:" not in log and "ERROR:" not in log, "TD flow")
    props = dict(re.findall(r"^(\w+)\s+\w+\s+true\s+(\S+)", log, re.M))
    expected = controls(mask) | {"REG0_SD":"MI", "REG1_SD":"MI","DFFMODE":"FF"}
    check(props["PLACED_COL"]==x and props["PLACED_ROW"]==y and props["PLACED_OFFSET"]==z,
          "placement")
    check(expected.items() <= props.items(), "control attributes")
    work = root/"td"
    variants = []
    for stage in ("gate","route"):
        area = (work/(stage+".area")).read_text()
        check(dict(reg="2", gclk="1", pad="7").items() <=
              dict(re.findall(r"^#(\w+)\s+(\d+)",area,re.M)).items(), "resources")
        if stage == "route":
            check(dict(re.findall(r"^\s*(\w+)\s+(?:INPUT|OUTPUT)\s+P(\d+)\s+LVCMOS33", area, re.M))
                  == PINS, "pad binding")
        v = (work/(stage+".v")).read_text().split("module truth_probe",1)[1]
        check(v.count("EG_PHY_"+model.upper()+" #(")==1 and
              v.count("EG_PHY_GCLK spine (")==1 and
              all(item in v for item in (".clki(clk_dup_1)", ".clko(global_clk)", ".clk(global_clk)",
                                         ".mi({b_dup_1,a_dup_1})", ".q({yn_dup_1,y_dup_1})",
                                         ".ce(c_dup_1)", ".sr(d_dup_1)")), "register connection")
        for key, value in expected.items():
            literal = f'.{key}("{value}")'
            check(v.count(literal)==1,"physical attribute "+key)
            v = v.replace(literal,"."+key)
        variants.append(v)
    pnl = (work/"design.pnl").read_text().split("Pnl Version: 2.0",1)[1]
    check("package EG4S20NG88;" in pnl and f"location {tile}_{z};" in pnl and
          "model "+model+";" in pnl and "model gclk;" in pnl, "physical site")
    for key, value in controls(mask).items():
        check(pnl.count("\n\t\t\t"+key+":"+value+"\n")==1, "PNL "+key)
        pnl = pnl.replace("\n\t\t\t"+key+":"+value+"\n","\n\t\t\t"+key+"\n")
    clk = pnl.split("\n\tnet clk_dup_1\n")[1].split("\n\t}")[0]
    check("spine, clki," in clk and "gclkiob_5" in clk and
          tile+".gclk" in clk and f"{tile}.slice[{z}].clk;" in clk, "clock route")
    forwarded = pnl.split("\n\tnet global_clk\n")[1].split("\n\t}")[0]
    check("spine, clko," in forwarded and "element, clk," in forwarded, "clock output")
    sdf = (work/"route.sdf").read_text()
    return (payload((work/"design.bit").read_bytes()), (pnl, *variants, arcs(sdf,mask)), sdf)


def train():
    locate = predictor(reference.pads(Path("/package/td.log").read_text(errors="replace")))
    tables = json.loads(Path("/tables-10.json").read_text())
    reserved = set(n for fields in tables.values() for n in fields)
    for z in (0,1):
        reserved.update(locate(START+"z"+str(z)))
    check(len(reserved)==192,"table footprint")
    all_controls = {}
    for z in range(4):
        site = START+"z"+str(z)
        original, frame, _ = observe("/first",site,0)
        rows = []
        for mask in TRAIN[1:]:
            image, observed, _ = observe("/train",site,mask)
            check(frame == observed, "different route or attributes")
            difference = differences(image,original)
            check(len(difference)==1 and not difference.intersection(reserved), "field uniqueness")
            reserved.update(difference)
            bit, = difference
            rows.append((bit,state(original,bit)))
        all_controls[str(z)] = rows
    check(len(reserved) == 216,"control footprint")
    anchor = locate(START+"z0")[0]
    fields = {}
    for tile in TARGETS:
        shift = locate(tile+"z0")[0] - anchor
        for z, rows in all_controls.items():
            fields[tile+"z"+z] = [(pos+shift, level) for pos,level in rows]
    for name, value in (("training",all_controls), ("prediction",fields)):
        with Path("/prepared",name+".json").open("x") as f:
            json.dump(value,f)
    return dict(samples=28, shared=16, lane=8, overlapping_truth=0, positions=len(fields))


def decode(image, fields, mask):
    check(len(fields) == 6, "missing field")
    sample = sum((state(image,pos)^level) << i for i,(pos,level) in enumerate(fields))
    check(sample == mask % 64, "control value")


def verify():
    from native import template, envelope
    fields = json.loads(Path("/prediction.json").read_bytes())
    check(set(fields) == {tile+"z"+str(z) for tile in TARGETS for z in range(4)}, "missing position")
    fixed = template(Path("/test", TARGETS[0]+"z0/0/td/design.bit").read_bytes())
    report = {}
    queries = []
    faults = []
    clock = Counter()
    for site, rows in fields.items():
        changes = []
        for mask in TEST:
            image, circuit, sdf = observe("/test",site,mask)
            if not mask:
                baseline = circuit
                original = image
            check(circuit == baseline, "reconnected network")
            decode(image, rows, mask)
            delta = differences(image,original)
            check(delta == {loc for i, (loc, _) in enumerate(rows) if mask >> i & 1}, "extra fields")
            changes.append(len(delta))
            clock[("fall" if mask & 1 else "rise") + ("_async" if mask & 2 else "_sync")] += 1
            raw = Path("/test",site,str(mask),"td/design.bit").read_bytes()
            if not queries:
                faults.append(reject("clock edge", arcs, sdf.replace("(posedge clk)", "(negedge clk)",1), mask))
                faults.append(reject("control check", arcs, sdf.replace("SETUPHOLD sr", "RECREM sr"), mask))
                faults.append(reject("missing field", decode, image, rows[:-1], mask))
                wrong = [r.copy() for r in rows]
                wrong[0][1] ^= 1
                faults.append(reject("control value",decode,image,wrong,mask))
                bad = bytearray(raw)
                bad[raw.index(b"\n\n")+2+154+1258*496+490] ^= 1
                faults.append(reject("frame 1258 CRC",payload,bytes(bad)))
                with Path("/prepared/broken.bit").open("xb") as f:
                    f.write(bad)
            if mask == 41:
                faults.append(reject("control value", decode, image, rows[:4]+rows[4:][::-1], mask))
            part = Path("/part").read_text()
            with Path("/prepared",str(len(queries))+".toml").open("x") as f:
                f.write(part+envelope(raw, fixed, "truth_probe"))
            queries.append(dict(site=site, mask=mask, fields=rows))
        check(changes == [0,6,3,3,0], "unexpected changes")
        report[site] = changes
    with Path("/prepared/queries.json").open("x") as f:
        json.dump(queries,f)
    return dict(changes=report, sdf=clock, rejected=faults, restored=True)


if __name__ == "__main__":
    if sys.argv[1] == "inferred":
        from inferred import run
        result = run()
        print(json.dumps(result,indent=2))
        raise SystemExit(0 if result["passed"] else 1)
    action = {"train":train, "verify":verify}[sys.argv[1]]
    print(json.dumps(action(),indent=2))
