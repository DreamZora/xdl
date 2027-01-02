"""Offline content and placement oracle. Do not publish vendor records or address lists."""
from collections import Counter
from pathlib import Path
import json
import re
import sys

from frames import check
from readback import payload, reject
from projection import frames
from fixtures import CHECKS, LABELS, ORIGINAL, PADS
from predict import predictor, differences
import check as reference


def word(case, row):
    if case == "zero":
        return 0
    if case == "ones":
        return 15
    if case == "affine":
        return (11*row + 5) % 16
    value = sum((plane >> row & 1) << i for i, plane in enumerate(ORIGINAL))
    if case in ("first", "restore"):
        return value
    if case in LABELS:
        return value ^ sum((1 << i) for i in range(4) if (4*row+i+1) & (1 << LABELS.index(case)))
    if case == "low":
        return value ^ int(row == 0)
    if case == "high":
        return value ^ (8 if row == 15 else 0)
    raise ValueError(case)


def bits(case):
    return [word(case, i//4) >> (i%4) & 1 for i in range(64)]


def wiring(pnl, table, tile="x1y19", extra=False):
    head, *nets = pnl.split("\n\tnet ")
    check("package EG4S20NG88;" in head and "Pnl Version: 2.0" in head, "target")
    lanes = []
    for i, mode in enumerate(("DPRAM", "DPRAM", "RAMW")):
        cell = head.split(f"\n\tinstance rows_syn_{i+1}\n")[1].split("\n\t}")[0]
        check(f"location {tile}_{i};" in cell and f"MODE:{mode}" in cell, "placement")
        check(("model mslice;" if i < 2 else "model lslice;") in cell, "resource")
        lanes.extend(re.findall(r"INIT_LUT[01]=16'b([01]{16})", cell))
    check(lanes == table, "logical lanes")
    inputs = {pin: [] for pin in PADS}
    inputs["clk"] = [("spine", "clki")]
    inputs["we"] = [("rows_syn_3", "e[0]")]
    for i, pin in enumerate("abcd"):
        inputs[pin] = [(f"rows_syn_{z}", f"{pin}[{n}]") for z in (1, 2) for n in range(2)]
        inputs[f"di[{i}]"] = [("rows_syn_3", pin+"[1]")]
        inputs[f"wa[{i}]"] = [("rows_syn_3", pin+"[0]")]
    for i, pin in enumerate(("y", "q1", "q2", "q3")):
        inputs[pin] = [(f"rows_syn_{1+i//2}", f"f[{i%2}]")]
    expected = {k+"_dup_1": v+[(k+"_syn_2", "do[0]" if k in ("y","q1","q2","q3") else "di")]
                for k,v in inputs.items()}
    expected["global_clk"] = [("rows_syn_3","clk"), ("spine","clko")]
    for i, pin in enumerate(("mode","we","wclk"), 4):
        expected[f"rows_syn_{i}"] = [(f"rows_syn_{z}", "dpram_"+pin) for z in range(1,4)]
    for i in range(4):
        expected[f"rows_syn_7[{i}]"] = [(f"rows_syn_{z}", f"dpram_waddr[{i}]") for z in range(1,4)]
        expected[f"rows_syn_11[{i}]"] = [("rows_syn_3", f"dpram_di[{i}]"),
                                        (f"rows_syn_{1+i//2}", f"dpram_di[{i%2}]")]
    for block in nets:
        name = block.splitlines()[0]
        actual = re.findall(r"^\s+([^,\s]+), ([^,\s]+), \[\d+,\d+\] ;$", block, re.M)
        if extra:
            actual = [(inst,pin) for inst,pin in actual if inst != "logic_cell"]
            if name in ("_al_n0","function_q_dup_1","f_dup_1","e_dup_1"):
                continue
        check(name in expected and Counter(actual) == Counter(expected.pop(name)), "endpoints "+name)
        if name == "clk_dup_1":
            check(f"{tile}.slice[2].clk;" in block and "gclk" in block, "clock distribution")
    check(not expected, "missing net")


def hardware(root, case):
    log = (root/"td.log").read_text(errors="replace")
    check(json.loads((root/"sample.json").read_text())["steps"][0]["exit_code"] == 0, "TD exit")
    check("Build number = 6.2.3.218141" in log and "41.666ns (24MHz)" in log and
          "2 mslices, 1 lslices, 18 pads, 0 brams, 0 dsps" in log and
          "net num: 18, pip num: 173" in log and
          not re.search(r"ERROR:|WARNING:|Warning:", log), "tool, clock or resources")
    output = root/"td"
    table = ["".join(str(word(case, r) >> b & 1) for r in reversed(range(16))) for b in range(4)]
    pnl = (output/"design.pnl").read_text()
    wiring(pnl, table)
    def mask(text):
        return re.sub(r"(INIT_LUT[01].16'b)[01]{16}", r"\1", text)
    views = [mask(pnl[pnl.index("Pnl Version:"):])]
    for stage in ("gate","route"):
        area = (output/(stage+".area")).read_text()
        stats = dict(re.findall(r"^#(\w+)\s+(\d+)", area, re.M))
        check(dict(lut="6",reg="0",pad="18",bram="0",bram32k="0",gclk="1").items() <= stats.items(),
              "area "+stage)
        if stage == "route":
            pads = re.findall(r"^\s*(\S+)\s+(INPUT|OUTPUT)\s+P(\d+)\s+LVCMOS33\s", area, re.M)
            check(sorted(pads) == sorted((p, "OUTPUT" if p in ("q1","q2","q3","y") else "INPUT", str(n))
                                         for p,n in PADS.items()), "pins")
        rtl = (output/(stage+".v")).read_text()
        check(re.findall(r"\.INIT_LUT[01]\(16'b([01]{16})", rtl) == table, stage+" initial values")
        check(all(s in rtl for s in (".clki(clk_dup_1)", ".clko(global_clk)", ".clk(global_clk)",
                                     ".dpram_di(rows_syn_11[1:0])", ".dpram_di(rows_syn_11[3:2])",
                                     ".f({q1_dup_1,y_dup_1})", ".f({q3_dup_1,q2_dup_1})")),
              "physical netlist")
        views.append(mask(rtl[rtl.index("module truth_probe"):]))
    sdf = (output/"route.sdf").read_text()
    setup = re.findall(r"\(SETUPHOLD (\w\[\d\]) \(posedge clk\)", sdf)
    check(sorted(setup) == sorted([f"{p}[{i}]" for p in "abcd" for i in range(2)]+["e[0]"]), "write edge")
    for z in (1,2):
        section = sdf.split(f"(INSTANCE rows_syn_{z})")[1].split("(CELLTYPE")[0]
        for p in "abcd":
            for i in range(2):
                check(f"(IOPATH {p}[{i}] f[{i}]" in section, "read arc")
    views.append(re.sub(r"^\s*\(DATE [^\n]+$", "", sdf, flags=re.M))
    return views, payload((output/"design.bit").read_bytes())


def addresses(locate, extras):
    base = locate("x1y19z0")[0] - locate("x1y56z0")[0]
    planes = [locate("x1y19z"+str(z)) if lane == 0 else
              [p+base for p in extras[f"z{z}_F1"]] for z in range(2) for lane in range(2)]
    return [planes[i%4][i//4] for i in range(64)]


def recover(image, fields):
    check(len(set(fields)) == len(fields) == 64, "missing field")
    return [image[p//3904][p%3904//8] >> (7-p%8) & 1 for p in fields]


def review(case, value, fields):
    observed = recover(value, fields)
    check(observed == bits(case), "content "+case)


def train():
    locate = predictor(reference.pads(Path("/package/td.log").read_text(errors="replace")))
    extras = json.loads(Path("/fields.json").read_text())
    fields = addresses(locate, extras)
    identity, first = hardware(Path("/first"), "first")
    review("first", first, fields)
    labels = {}
    for i, name in enumerate(LABELS):
        view, raw = hardware(Path("/labels")/name, name)
        check(view == identity, "changed controls "+name)
        for at in differences(first, raw):
            labels[at] = labels.get(at, 0) | (1 << i)
    check(set(labels) == set(fields), "unexpected locations")
    check([labels[p] for p in fields] == list(range(1,65)), "lane or row order")
    text = Path("/sample.toml").read_text().replace('"@fields"', json.dumps(fields))
    with Path("/model/device.toml").open("x") as f:
        f.write(text)
    pairs(text, locate, extras)
    print(json.dumps(dict(positions=len(labels), frames=len({x//3904 for x in fields}), inverted=0,
                          dedicated_nets=11, user_nets=18, write_arcs=9, read_arcs=16)))


def logic_fields(locate, extras, tile, z):
    base = locate(tile+"z0")[0] - locate("x1y56z0")[0]
    return [p+base for lane in range(2) for kind in "FG" for p in extras[f"z{z}_{kind}{lane}"]]


def pairs(text, locate, extras):
    for mode in ("local", "conflict", "relocated"):
        header = text.replace('"register","frames"', '"register","logic","frames"')
        header = header.replace('resources=[', 'resources=["l3","adjacent","e","f","view","slot",', 1)
        header = header.replace('wires=[', 'wires=["e","f","view",', 1)
        if mode != "local":
            header = header.replace('base=0,resources=["m0"', 'base=0,resources=["slot","m0"')
        extra = [f'{{name="pin_{pin}",mode="{kind}",x=0,y={row},pad="{pin}",resources=["{pin}"],pins={{p="{pin}"}}}}'
                 for row,(pin,kind) in enumerate((("e","source"),("f","source"),("view","sink")), 23)]
        order = '["a","b","c","d","e","f"]'
        for x in ([1, 2] if mode == "relocated" else [1]):
            names = '["l3","slot"]' if x == 1 else '["adjacent"]'
            extra.append(f'{{name="logic{x}",mode="logic{x}",x={x},y=19,base=0,resources={names},'
                         'pins={a="r0",b="r1",c="r2",d="r3",e="e",f="f",o="view"}}')
            rows = logic_fields(locate, extras, f"x{x}y19", 3)
            header += (f'\n[modes.logic{x}]\nrole="logic"\ninputs={order}\noutput="o"\nresult="z"\n'
                       f'nodes=[{{name="z",op="table",address={order},offsets={rows}}}]\n')
        folder = Path("/model")/mode
        folder.mkdir()
        with (folder/"device.toml").open("x") as f:
            f.write(header.replace("sites=[\n", "sites=[\n"+",\n".join(extra)+",\n"))


def control_pins(rows, guard, previous, pins, q):
    check(rows["kind"] == "ram_collision_undefined_16x4:we-high:mask-none", "WE polarity")
    check(previous["inputs"] == {"CLK":pins["clk"], "D":pins["we"]}, "write history")
    check(guard["kind"] == "truth:1000" and
          sorted(guard["inputs"].values()) == sorted([pins["we"],previous["outputs"]["Q"]]),
          "read qualification")
    mapping = {"WE":pins["we"], "RE":guard["outputs"]["O"], "WCLK":pins["clk"], "RCLK":pins["clk"]}
    for stem, port in (("R","rd"),("W","wa"),("D","di")):
        mapping.update({f"{stem}{i}": pins[f"{port}[{i}]"] for i in range(4)})
    check(rows["inputs"] == mapping and rows["outputs"] == {f"Q{i}":q[f"q[{i}]"] for i in range(4)},
          "memory connections")


def native(root, case, fields, lut=None):
    delivery = root/"delivery"
    cells = json.loads((delivery/"circuit.json").read_bytes())["cells"]
    rows, = [c for c in cells if c["name"] == "rows"]
    previous, = [c for c in cells if c["kind"] == "dff"]
    guard, = [c for c in cells if c["kind"].startswith("truth:")]
    pins = {c["name"]:c["outputs"]["O"] for c in cells if c["kind"] in ("clock","input")}
    q = {c["name"]:c["inputs"]["I"] for c in cells if c["kind"] == "output"}
    control_pins(rows,guard,previous,pins,q)
    check(len(cells) == (21 if lut is None else 25), "native cell count")
    check(rows["params"] == bits(case), "memory parameters")
    count = sum(bits(case))
    image = frames((delivery/"image.bit").read_bytes())
    review(case, image, fields)
    if lut:
        addresses, expected, site = lut
        layout = json.loads((delivery/"layout.json").read_bytes())
        index, = [i for i,c in enumerate(cells) if c["kind"] == "lut"]
        cell = cells[index]
        check(layout["sites"][index] == site, "selected location")
        check(cell["inputs"] == {f"I{i}":pins[p] for i,p in enumerate(
            ("rd[0]","rd[1]","rd[2]","rd[3]","e","f"))} and cell["outputs"]["O"] == q["view"], "logic pins")
        check(recover(image, addresses) == cell["params"] == expected, "logic field")
        count += sum(expected)
    check(sum(int.from_bytes(p,"big").bit_count() for p in image) == count, "extra content")
    report = json.loads((delivery/"report.json").read_bytes())
    check(report["timing"] == "not_verified" and report["board"] == "not_run", "native coverage")
    return image, (rows,guard,previous,pins,q)


def verify():
    wires = reference.pads(Path("/package/td.log").read_text(errors="replace"))
    locate = predictor(wires)
    extras = json.loads(Path("/fields.json").read_text())
    fields = addresses(locate, extras)
    identity, first = hardware(Path("/first"), "first")
    base, controls = native(Path("/native/first"), "first", fields)
    edits = {}
    for case in CHECKS:
        view, actual = hardware(Path("/checks")/case, case)
        check(identity == view, "different hardware "+case)
        review(case, actual, fields)
        model, _ = native(Path("/native")/case, case, fields)
        diff = differences(first, actual)
        check(differences(base, model) == diff == {fields[i] for i in range(64)
              if bits(case)[i] != bits("first")[i]}, "all-frame difference "+case)
        edits[case] = len(diff)
    check(base == model and first == actual, "rollback")
    collision = Path("/native/unqualified")
    check(not (collision/"delivery").exists() and "cannot exclude same-word collision" in
          (collision/"error.log").read_text(), "collision rejection")
    wrong = [fields[i ^ 1] for i in range(64)]
    reversed_rows = [fields[i ^ 60] for i in range(64)]
    table = [f"{w:016b}" for w in ORIGINAL]
    pnl = Path("/first/td/design.pnl").read_text()
    bad = pnl.replace("rows_syn_1, f[0]", "rows_syn_2, f[0]", 1)
    corrupt = bytearray(Path("/first/td/design.bit").read_bytes())
    corrupt[corrupt.index(b"\n\n")+2+154+1258*496+490] ^= 1
    rows, *other = controls
    rejected = [reject("content first",review,"first",base,wrong),
                reject("content first",review,"first",first,reversed_rows),
                reject("missing field",recover,base,fields[:-1]),
                reject("WE polarity",control_pins,rows | {"kind":"ram_collision_undefined_16x4:we-low:mask-none"},*other),
                reject("endpoints y_dup_1",wiring,bad,table),
                reject("frame 1258 CRC",payload,bytes(corrupt))]
    wiring(pnl, table)
    control_pins(*controls)
    review("first",base,fields)
    result = dict(held=edits, rejected=rejected, collision_rejected=True, restored=True,
                  frames_per_image=1259, native_images=7, physical_images=14)
    result["placement"] = placements(locate, extras, fields)
    unpacked = recover(first, fields)
    result["initial"] = [sum(unpacked[r*4+i] << i for i in range(4)) for r in range(16)]
    print(json.dumps(result, indent=2))


def fail(root, coords, direct=False):
    code = json.loads((root/"sample.json").read_text())["steps"][0]["exit_code"]
    log = (root/"td.log").read_text(errors="replace")
    check(code == 1 and not (root/"td/design.bit").exists(), "failed placement produced output")
    check(f"PHY-9044 ERROR: Failed to spread special nets on location [{coords}]" in log and
          "PHY-9052 ERROR:" in log and ("PHY-5028" in log) == direct, "failure mechanism")


def lookup(word):
    return [(word >> i) & 1 for i in range(64)]


def colocated(root, words, ram_tile, logic_tile, z, locate, extras, tie=False):
    check(json.loads((root/"sample.json").read_text())["steps"][0]["exit_code"] == 0, "paired TD exit")
    log = (root/"td.log").read_text(errors="replace")
    check("2 mslices, 2 lslices, 21 pads, 0 brams, 0 dsps" in log and " ERROR:" not in log,
          "paired resources")
    warnings = re.findall(r"(\w+-\d+) (?:CRITICAL-)?WARNING:",log)
    check(warnings == (["HDL-5317"] if tie else []), "control warning")
    out = root/"td"
    pnl = (out/"design.pnl").read_text()
    wiring(pnl, [f"{w:016b}" for w in ORIGINAL], ram_tile, True)
    target = pnl.split("\n\tinstance logic_cell\n")[1].split("\n\t}")[0]
    check(f"location {logic_tile}_{z};" in target and "LSFXMUX0:FUNC6" in target and
          "LSFMUX0:FUNC5" in target and "LSFMUX1:FUNC5" in target, "logic position")
    for i in range(4):
        check(f"INIT_LUT{'FG'[i%2]}{i//2}=16'b{words >> (16*i) & 65535:016b}" in target, "logic table")
    for signal in "abcdef":
        net = pnl.split("\n\tnet "+signal+"_dup_1\n")[1].split("\n\t}")[0]
        for pin in (["mi[0]"] if signal == "f" else [signal+"[0]",signal+"[1]"]):
            check(f"logic_cell, {pin}," in net, "logic driver")
    check("logic_cell, fx[0]," in pnl.split("\n\tnet function_q_dup_1\n")[1].split("\n\t}")[0],"logic outlet")
    image = payload((out/"design.bit").read_bytes())
    check(recover(image,logic_fields(locate,extras,logic_tile,z)) == lookup(words), "logic contents")
    shift = locate(ram_tile+"z0")[0] - locate("x1y19z0")[0]
    review("first", image, [v+shift for v in addresses(locate,extras)])
    stripped = re.sub(r"(INIT_LUT[FG][01]=16'b)[01]{16}", r"\1", pnl[pnl.index("Pnl Version:"):])
    sdf = re.sub(r"^\s*\(DATE [^\n]+$", "", (out/"route.sdf").read_text(), flags=re.M)
    return image, (stripped, sdf)


def placements(locate, extras, fields):
    group = Path("/placement")
    fail(Path("/free"),"1,19")
    for case in ("blocked","shared","five","four"):
        fail(group/case,"1,19",case=="blocked")
    fail(Path("/controls/tie"),"1,19")
    fail(Path("/second/second"),"3,54")
    table = 0x62D983B2A6C50962
    colocated(group/"auto",table,"x1y19","x1y21",2,locate,extras)
    colocated(Path("/controls/far"),table,"x1y19","x2y19",3,locate,extras,True)
    colocated(Path("/second/near"),table,"x3y54","x4y54",3,locate,extras,True)
    before = logic_fields(locate,extras,"x1y19",3)
    after = logic_fields(locate,extras,"x2y19",3)
    native(Path("/pair/local"),"first",fields,(before,lookup(table),3))
    bad = Path("/pair/conflict")
    check(not (bad/"delivery").exists() and
          "no available lut site" in (bad/"error.log").read_text(), "unblocked local table")
    changes = {}
    saved = None
    for case, bit in (("neighbor",None), ("edit",63), ("row0",0), ("row32",32), ("rollback",None), ("again",None)):
        value = table if bit is None else table ^ (1 << bit)
        root = group/case if case in ("neighbor","edit","rollback") else Path("/unseen")/case
        actual, view = colocated(root,value,"x1y19","x2y19",3,locate,extras)
        path = Path("/pair")/("rollback" if case=="again" else case)
        model, _ = native(path,"first",fields,(after,lookup(value),4))
        if saved is None:
            saved, ref, identity = actual, model, view
        check(identity == view,"unstable logic pairing")
        diff = differences(actual,saved)
        check(diff == differences(model,ref) == (set() if bit is None else {after[bit]}), "different logic edits")
        changes[case] = len(diff)
    return dict(td_accepted=9, td_overflow=7, direct_conflict_warnings=1,
                unconnected_control_warnings=4, allocated_slots=3, adjacent_edits=changes,
                native_images=6, native_local_rejected=True)


if __name__ == "__main__":
    if sys.argv[1] == "train":
        train()
    elif sys.argv[1] == "verify":
        verify()
