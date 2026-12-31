"""Check whether the two line buffers survive lowering with their expected ports."""
from collections import Counter
from hashlib import sha256
import json
from types import SimpleNamespace

from ..stage7a.runner import invoke, success
from ..stage8a.small import ALLOWED
from ..stage8b.hardware.audit import flops, mapped, module_for, shape
from ..stage8b.hardware.runner import replay
from ..syntax.verify_rtl import check_language, run, write_dut, yosys_read

BANKS = ("recent", "older")


def state(case):
    x, y = (case.width - 1).bit_length(), (case.height - 1).bit_length()
    return dict(storage=2 * case.width * case.bits, tails=6 * case.bits,
                output=9 * case.bits + x + y + 2, counters=x + y)


def audit_banks(case, module):
    banks = [c for c in module["cells"].values() if c["type"].startswith("$mem")]
    if sorted(c["parameters"]["MEMID"].lstrip("\\") for c in banks) != sorted(BANKS):
        raise ValueError("missing, duplicated or renamed line buffers")
    bank = SimpleNamespace(width=case.bits, depth=case.width)
    for cell in banks:
        if shape(bank, dict(cells={"one": cell}, ports=module["ports"])):
            raise ValueError("line buffer must have a combinational read")


def audit_gates(case, module):
    wires = module["netnames"]
    bits = []
    for name in BANKS:
        for i in range(case.width):
            wire = wires[f"xumi${name}${i}"]
            if "init" in wire["attributes"] or len(wire["bits"]) != case.bits:
                raise ValueError("unexpected initialization or size of a line buffer")
            bits.extend(wire["bits"])
    enabled = []
    for cell in module["cells"].values():
        pins = cell["connections"]
        if any(len(pin) != 1 for pin in pins.values()):
            raise ValueError("multi-bit gate primitive")
        if "DFF" in cell["type"] and pins["C"] != module["ports"]["clk"]["bits"]:
            raise ValueError("wrong storage clock")
        if cell["type"] == "$_DFFE_PP_":
            enabled.extend(pins["Q"])
    if len(set(bits)) != len(bits) or Counter(enabled) != Counter(bits):
        raise ValueError("line buffers must have disjoint sets of enabled flip-flops")


def placement(source, code, case, target, mapping):
    """Locate both physical buffers in the exact artifact used for simulation."""
    lines = code.splitlines()
    if sha256(code.encode()).hexdigest() != mapping["outputs"][target]["sha256"]:
        raise ValueError(f"stale output digest for {target}")
    memories = mapping["definitions"][case.top]["memories"]
    if set(memories) != set(BANKS):
        raise ValueError("wrong bank inventory")
    for name, m in memories.items():
        decl = m["source"]
        line = source.splitlines()[decl["line"] - 1]
        if line[decl["column"] - 1:decl["end_column"] - 1] != name:
            raise ValueError(f"wrong declaration of {name}")
        if (m["depth"] != case.width or m["width"] != case.bits or m["image"] is not None
                or m["read"]["mode"] != "read_now"
                or any(m[k]["address"]["references"] != ["x"] for k in ("read", "write"))):
            raise ValueError("wrong storage shape or column")
        loc = m[target]
        if target == "gates":
            for i, entry in zip(range(case.width), loc["words"], strict=True):
                if lines[entry["line"] - 1].split()[-1] != f"\\xumi${name}${i}":
                    raise ValueError(f"missing {name}[{i}] in gates")
        elif target == "rtlil":
            if lines[loc["line"] - 1].strip() != "cell $mem_v2 " + loc["name"]:
                raise ValueError(f"missing {name} in rtlil")
        elif lines[loc["line"] - 1][loc["column"] - 1:loc["end_column"] - 1] != name:
            raise ValueError(f"missing {name} in {target}")


def hardware(work, command, case, source, rows, target, mapping, fault=None):
    code = success(invoke(work, command, "--emit", target))
    placement(source, code, case, target, mapping)
    if target in ("sv", "v"):
        write_dut(work, code, target)
        read = yosys_read(target)
        inspect = "proc; opt; memory_share; memory_collect; opt_clean"
        original = f"dut.{target}"
    else:
        (work / "dut.il").write_text(code)
        read = "read_rtlil dut.il"
        inspect = "write_verilog -noattr raw.v"
        original = "raw.v"
    run(work, "yosys", "-q", "-p",
        f"{read}; hierarchy -check -top Window; design -save source; "
        f"{inspect}; check -assert; write_json raw.json; design -load source; "
        "synth -top Window -flatten -noabc; check -assert; scc -expect 0; "
        "select -assert-none t:$mem*; write_json mapped.json; write_verilog -noattr mapped.v",
        timeout=120)
    if target in ALLOWED:
        check_language(work, "v", "raw")
    check_language(work, "v", "mapped")

    def load(name):
        return module_for(case, json.loads((work / f"{name}.json").read_text())["modules"])

    module = load("raw")
    cells = module["cells"].values()
    kinds = Counter(c["type"] for c in cells)
    if target == "gates":
        audit_gates(case, module)
    else:
        audit_banks(case, module)
    if target in ALLOWED:
        extra = {"$_DFFE_PP_"} if target == "gates" else {"$mem_v2"}
        if kinds.keys() - ALLOWED[target] - extra:
            raise ValueError(f"unexpected cell in {target}: {kinds}")
        array_bits = state(case)["storage"] if target == "rtlil" else 0
        if flops(cells) + array_bits != sum(state(case).values()):
            raise ValueError("wrong pre-synthesis state size")
    netlist = mapped(load("mapped"))
    replay(work, case, rows, original, fault)
    return dict(bytes=len(code.encode()), sha256=sha256(code.encode()).hexdigest(),
                raw_cells=kinds, raw_flops=flops(cells), mapped=netlist)
