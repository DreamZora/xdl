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


def wiring(pnl, table):
    head, *nets = pnl.split("\n\tnet ")
    check("package EG4S20NG88;" in head and "Pnl Version: 2.0" in head, "target")
    lanes = []
    for i, mode in enumerate(("DPRAM", "DPRAM", "RAMW")):
        cell = head.split(f"\n\tinstance rows_syn_{i+1}\n")[1].split("\n\t}")[0]
        check(f"location x1y19_{i};" in cell and f"MODE:{mode}" in cell, "placement")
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
        check(name in expected and Counter(actual) == Counter(expected.pop(name)), "endpoints "+name)
        if name == "clk_dup_1":
            check("x1y19.slice[2].clk;" in block and "gclk" in block, "clock distribution")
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
    mask = lambda s: re.sub(r"(INIT_LUT[01].{1}16'b)[01]{16}", r"\1", s)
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


if __name__ == "__main__":
    if sys.argv[1] == "train":
        train()
