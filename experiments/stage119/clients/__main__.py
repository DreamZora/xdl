"""Replay two independent applications against a single logical table each."""
import argparse
import json
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

from experiments.axi_lite.replay import simulation
from experiments.baselines.runner import check_fault
from experiments.rtl_map.audit import require
from experiments.stage5.runner import edit
from experiments.stage6a.oracle import vectors_text
from experiments.stage7a.runner import check_hierarchy, invoke, success
from experiments.stage13.cases import Case
from experiments.stage46a.hardware import hardware

HERE = Path(__file__).resolve().parent


def fetch():
    inputs = dict(clk=1, rst=1, issue=1, subtract=1, rs1=3, rs2=3, retire=1, rd=3, word=8, lanes=8)
    outputs = dict(lhs=8, rhs=8, result=8)
    table = {}
    rows = []
    collisions = 0
    old = dict(lhs=0, rhs=0, result=0)

    def cycle(issue, sub, left, right, retire, dest, word, lanes, rst=0):
        nonlocal old, collisions
        pins = dict(rst=rst, issue=issue, subtract=sub, rs1=left, rs2=right,
                    retire=retire, rd=dest, word=word, lanes=lanes)
        value = old
        if rst:
            value = dict(lhs=0, rhs=0, result=0)
        else:
            if retire:
                table[dest] = (table.get(dest, 0) & ~lanes) | (word & lanes)
            if issue:
                if retire and lanes and dest in (left, right):
                    collisions += 1
                a, b = table[left], table[right]
                value = dict(lhs=a, rhs=b, result=(a - b if sub else a + b) % 256)
        rows.append((pins, value, old))
        old = value

    cycle(0, 0, 0, 0, 0, 0, 0, 0, rst=1)
    for i in range(8):
        cycle(0, 0, 0, 0, 1, i, (i + 1)*17, 255)
    cycle(1, 0, 0, 1, 1, 0, 244, 15)   # 17 -> 20 and read it on the same edge.
    cycle(0, 1, 1, 0, 1, 0, 255, 240)  # Independent writeback while issue stalls.
    cycle(1, 1, 0, 0, 1, 0, 0, 1)
    rng = Random(119)
    for i in range(256):
        left, right = rng.randrange(8), rng.randrange(8)
        cycle(int(i % 5 != 0), i % 2, left, right, int(i % 4 != 0),
              rng.choice([left, right, i % 8]), rng.randrange(256), i, int(i == 97))
    for i in range(8):
        cycle(1, 1, i, 7-i, 0, 0, 0, 0)
    return Case("operand_fetch", {}, inputs, outputs, rows), collisions


def color():
    inputs = dict(clk=1, rst=1, refresh=3, ri=3, gi=3, bi=3, paint=1, index=3, word=6, lanes=6)
    outputs = dict(rgb=18, luma=8)
    table = {}
    channels = [0, 0, 0]
    rows = []
    collisions = 0
    old = dict(rgb=0, luma=0)

    def cycle(refresh, r, g, b, paint, index, word, lanes, rst=0):
        nonlocal old, collisions
        pins = dict(rst=rst, refresh=refresh, ri=r, gi=g, bi=b, paint=paint,
                    index=index, word=word, lanes=lanes)
        if rst:
            channels[:] = [0, 0, 0]
        else:
            hits = False
            for i, address in enumerate((r, g, b)):
                if refresh >> i & 1:
                    channels[i] = table[address] if address < 5 else 0
                    hits |= address == index
            if paint and index < 5:
                if hits and lanes:
                    collisions += 1
                table[index] = (table.get(index, 0) & ~lanes) | (word & lanes)
        red, green, blue = channels
        value = dict(rgb=red * 4096 + green * 64 + blue, luma=red + 2 * green + blue)
        rows.append((pins, value, old))
        old = value

    cycle(0, 0, 0, 0, 0, 0, 0, 0, rst=1)
    for i in range(5):
        cycle(0, 0, 0, 0, 1, i, 9*i + 1, 63)
    cycle(7, 0, 1, 2, 1, 1, 63, 7)  # Old green=10, next green=15.
    cycle(2, 3, 1, 4, 0, 0, 0, 0)
    rng = Random(219)
    for i in range(256):
        r, g, b = (rng.randrange(8) for _ in range(3))
        cycle(i % 8, r, g, b, int(i % 3 != 0), rng.choice([r, g, b, i % 8]),
              rng.randrange(64), i % 64, int(i == 175))
    for i in range(8):
        cycle(7, i, i, i, 0, 0, 0, 0)
    return Case("rgb_luma", {}, inputs, outputs, rows), collisions


# All mutations target application wiring and preserve the component parameters.
FAULTS = {
    "operand_fetch": {
        "reversed_sources": ("cat(rs2, rs1)", "cat(rs1, rs2)", (10, "after", "lhs", 20, 34)),
        "unmasked": ("mask = lanes", "mask = lanes | 255", (10, "after", "lhs", 20, 244)),
    },
    "rgb_luma": {
        "reversed_colors": ("cat(bi, cat(gi, ri))", "cat(ri, cat(gi, bi))",
                            (7, "after", "rgb", 4755, 78465)),
        "unmasked": ("mask = lanes", "mask = lanes | 63", (8, "after", "rgb", 5075, 8147)),
    },
}


def graph(top, family):
    if top == "operand_fetch":
        site, r, w, d, policy = "file", 2, 8, 8, 2
    else:
        site, r, w, d, policy = "palette", 3, 6, 5, 1
    prefix = family + "$memory$$"
    bank = prefix + f"multi_read$R${r}$W${w}$D${d}$POLICY${policy}"
    leaf = prefix + f"read_copy$W${w}$D${d}"
    nodes = {top: {site: bank}, bank: {f"copy$gen${i}": leaf for i in range(r)}, leaf: {}}
    if policy == 2:
        bypass = prefix + f"forward_mask$W${w}"
        nodes[bank].update({f"bypass$gen${i}": bypass for i in range(r)})
        nodes[bypass] = {}
    return nodes


def forwarding(work):
    # The last hardware pass leaves its flattened result in mapped.json.
    module = json.loads((work / "mapped.json").read_text())["modules"]["operand_fetch"]
    flops = {q for cell in module["cells"].values() if "DFF" in cell["type"]
             for q in cell["connections"]["Q"]}
    names = module["netnames"]
    masks = [names[f"file.bypass$gen${i}.chosen"]["bits"] for i in range(2)]
    words = [names[f"file.bypass$gen${i}.incoming"]["bits"] for i in range(2)]
    bits = set(masks[0] + masks[1] + words[0])
    require(words[0] == words[1] and len(bits) == 24 and bits <= flops, "forwarding changed")
    return len(bits)


def exercise(work, compiler, case, collisions, standard):
    top = case.name
    family = "std" if standard else "trial"
    root = standard or HERE.parent / "lib"
    filename = f"{top}.xum"
    app = work / filename
    tool = [compiler, filename]
    command = [*tool, "--library-root", root]
    (work / "vectors.jsonl").write_text(vectors_text(case))

    def run(cmd, hierarchy, fault=None):
        raw = success(invoke(work, cmd, "--emit", "netmap"))
        (work / "map.json").write_text(raw)
        check_hierarchy(json.loads(raw)["definitions"], hierarchy)
        if fault:
            check_fault(invoke(work, cmd, "--sim", "vectors.jsonl"), cmd, case, fault)
        else:
            simulation(work, cmd, "interpreter", case.vectors)
        return hardware(work, cmd, case, hierarchy, fault)

    app.write_text((HERE / "direct" / filename).read_text())
    direct = run(tool, {top: {}})
    normal = edit((HERE / filename).read_text(), "import trial.memory", f"import {family}.memory")
    hierarchy = graph(top, family)
    faults = {}
    for name, (old, new, expected) in FAULTS[top].items():
        app.write_text(edit(normal, old, new))
        run(command, hierarchy, expected)
        faults[name] = expected
    app.write_text(normal)
    restored = run(command, hierarchy)
    report = dict(cycles=len(case.vectors), collisions=collisions,
                  direct=direct, library=restored, faults=faults)
    if top == "operand_fetch":
        report["forwarding_flops"] = forwarding(work)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--standard", type=Path, help="explicit standard root containing std.memory")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    standard = args.standard.resolve(strict=True) if args.standard else None
    with TemporaryDirectory() as tmp:
        scores = {case.name: exercise(Path(tmp), compiler, case, collisions, standard)
                  for case, collisions in (fetch(), color())}
    print(json.dumps(scores, indent=2, sort_keys=True))
