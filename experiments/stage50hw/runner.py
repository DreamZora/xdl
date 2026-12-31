"""Every emitted file is tied to the same input and independently replayed."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .baseline import SOURCES, copy, stages
from . import wide
from ..baselines.runner import replay_hw
from ..rtl_map.audit import require, token
from ..stage5.runner import edit
from ..stage6a.oracle import vectors_text
from ..stage7a.runner import check_ports, invoke, success
from ..stage7d.measure import digest
from ..stage8a.small import check_cells
from ..stage13.hardware import logic
from ..stage22.hardware import FORMATS, replay
from ..stage22.project import refusal
from ..stage46b.runner import simulate
from ..syntax.verify_rtl import check_language, run

# First differences are fixed before any run against the new compiler.
FAULTS = {
    "Fir5": ("smul(d1, c1)", "umul(d1, c1)", (4, "after", "acc", 517824, 9920)),
    "BlockAddress": ("umul(row, pitch)", "smul(row, pitch)", (2, "after", "address", 786303, 526335)),
    "BlockAddress-stall": ("next result = ready ?", "next result = valid_in ?",
                           (3, "after", "address", 786303, 0)),
    "Products_A3_B3": ("smul(a, b)", "umul(a, b)", (13, "after", "signed_full", 60, 4)),
    "Products_A1_B65": ("umul(a, b)", "umul(a, b) & 18446744073709551615",
                         (12, "after", "unsigned_full", 1 << 64, 0)),
}


def expected_products(case, mutation):
    if case.name == "Products":
        a, b = case.params.values()
        return [(a, b, 0), (a, b, int(mutation != "Products_A3_B3"))]
    if case.name == "Fir5":
        return [(8, 8, int(i != 1 or not mutation)) for i in range(5)]
    if case.name == "BlockAddress":
        return [(7, 11, int(mutation == case.name))]
    return [(3, 4, 1)]*6 + [(3, 4, 0)]*4 + [(7, 2, 1)]


def inspect(work, cmd, case, expected):
    text = success(invoke(work, cmd, "--emit", "netmap", timeout=90))
    meta = json.loads(text)
    path = work / cmd[1]
    require(meta["sources"] == {cmd[1]: digest(path)}, "wrong map sources")
    require(meta["paths"] == {case.name: case.name}, "unexpected child logic")
    nodes = json.loads(success(invoke(work, cmd, "--emit", "ir")))["nodes"]
    lines = path.read_bytes().splitlines()
    found = []
    for n in nodes:
        if n["op"] in ("umul", "smul"):
            a, b = (nodes[i]["width"] for i in n["args"])
            require(n["width"] == a+b and n["type"] == f"uint[{a+b}]", "wrong result width")
            require(token(lines, n["at"]).decode() == n["op"], "wrong product location")
            found.append((a, b, int(n["op"] == "smul")))
    require(Counter(found) == Counter(expected), f"{case.key} {found} vs {expected}")
    return meta["outputs"], sha256(text.encode()).hexdigest(), len(nodes)


def word_hardware(work, case, text, expected, failure):
    # 8a intentionally allows only historical primitives. Check $mul here
    # along with the pre-existing word cells and their normal shape.
    (work/"dut.il").write_text(text)
    top = case.name
    read = f"read_rtlil dut.il; hierarchy -check -top {top}; check -assert; "
    run(work, "yosys", "-q", "-p", read+"write_json raw.json; write_verilog -noattr raw.v")
    raw = json.loads((work/"raw.json").read_bytes())["modules"][top]
    check_ports(raw, case.inputs, case.outputs)
    cells = raw["cells"].values()
    check_cells("rtlil", [c["type"] for c in cells if c["type"] != "$mul"])
    require(sum(len(c["connections"].get("Q", ())) for c in cells) == case.state_bits, "raw state mismatch")
    found = []
    for c in cells:
        if c["type"] != "$mul":
            continue
        p = {k: int(v, 2) for k, v in c["parameters"].items()}
        a, b = p["A_WIDTH"], p["B_WIDTH"]
        require(p["Y_WIDTH"] == a + b and p["A_SIGNED"] == p["B_SIGNED"], f"bad multiplier {p}")
        require(all(len(bits) == p[f"{k}_WIDTH"] for k, bits in c["connections"].items()), "bad pins")
        found.append((a, b, p["A_SIGNED"]))
    require(Counter(found) == Counter(expected), f"raw multipliers {found} vs {expected}")
    if wide.wide(case):
        return wide.hardware(work, case, {case.name: {}}, "rtlil", text)
    run(work, "yosys", "-q", "-p", read+
        f"synth -top {top} -flatten -noabc; check -assert; scc -expect 0; "
        "write_json mapped.json; write_verilog -noattr mapped.v", timeout=120)
    for name in ("raw", "mapped"):
        check_language(work, "v", name)
        (work/"dut.v").write_bytes((work/f"{name}.v").read_bytes())
        replay_hw(work, case, "v", failure)
    mapped = json.loads((work/"mapped.json").read_bytes())["modules"][top]
    check_ports(mapped, case.inputs, case.outputs)
    cost = logic(mapped)
    if not failure:
        require(cost["flops"] == case.state_bits, f"mapped state mismatch {cost}")
    return cost


def execute(exe, jit, case, mutation, quick):
    with TemporaryDirectory(prefix="xumi-50-op-") as tmp:
        work = Path(tmp)
        path = SOURCES[case.name]
        copy(work, [path])
        cmd = stages([exe, str(path)], case)
        failure = None
        if mutation:
            old, new, failure = FAULTS[mutation]
            (work/path).write_text(edit((work/path).read_text(), old, new))
        expected = expected_products(case, mutation)
        outputs, netmap, nodes = inspect(work, cmd, case, expected)
        (work/"vectors.jsonl").write_text(vectors_text(case))
        engines = {"interpreter": simulate(work, cmd, case, "interpreter", failure)}
        orc = [jit, *cmd[1:]]
        width = max(case.outputs.values())
        if width > 128:
            engines["orc"] = refusal(work, [*orc, "--sim", "vectors.jsonl", "--engine", "orc"],
                                     "E_TARGET", f"got {width} bits")
        else:
            engines["orc"] = simulate(work, orc, case, "orc", failure)
        cost = {}
        if not quick:
            for fmt in FORMATS:
                text = success(invoke(work, cmd, "--emit", fmt, timeout=90))
                require(sha256(text.encode()).hexdigest() == outputs[fmt]["sha256"], "stale output")
                if fmt == "rtlil":
                    cost[fmt] = word_hardware(work, case, text, expected, failure)
                elif wide.wide(case):
                    cost[fmt] = wide.hardware(work, case, {case.name: {}}, fmt, text)
                else:
                    cost[fmt] = replay(work, case, {case.name: {}}, fmt, text, failure, case.state_bits)
        return dict(samples=len(case.vectors), vectors=digest(work/"vectors.jsonl"), engines=engines,
                    first_difference=failure, nodes=nodes, multipliers=expected, netmap=netmap,
                    outputs={k: v["sha256"] for k, v in outputs.items()}, cost=cost)
