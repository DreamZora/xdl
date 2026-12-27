"""Compare equal synthesis recipes. Inspect intermediates only in fresh processes."""

from collections import Counter
from functools import lru_cache
from hashlib import sha256
import json

from ..syntax.verify_rtl import run

TARGETS = ("sv", "v", "rtlil", "gates")
FINE = "opt -fast -full; memory_map; opt -full"
SAVE = "check -assert; scc -expect 0; select -assert-none t:$mem*; write_json mapped.json"


def start(t, top):
    read = {"sv": "read_verilog -sv dut.sv", "v": "read_verilog dut.v"}.get(t, "read_rtlil dut.il")
    return f"{read}; hierarchy -check -top {top}; "


def synth(work, t, top, *, legacy=False):
    script = start(t, top)
    if legacy:
        inspect = ("proc; write_json ports.json; opt; memory_share; memory_collect; opt_clean"
                   if t in ("sv", "v") else "write_verilog -noattr raw.v")
        script += f"design -save original; {inspect}; check -assert; write_json raw.json; design -load original; "
    script += f"synth -top {top} -flatten -noabc; {SAVE}; write_verilog -noattr mapped.v"
    run(work, "yosys", "-q", "-p", script, timeout=90)
    modules = json.loads((work / "mapped.json").read_bytes())["modules"]
    if set(modules) != {top}:
        raise ValueError("incomplete flatten")
    return modules[top]


def summary(m, fir=False):
    cells = {k: c for k, c in m["cells"].items() if c["type"] != "$scopeinfo"}
    if any(not c["type"].startswith("$_") or "LATCH" in c["type"] for c in cells.values()):
        raise ValueError("unexpected primitive")
    outputs = {b: k for k, c in cells.items() for p, bits in c["connections"].items()
               if c["port_directions"][p] == "output" for b in bits}
    regs = {k for k, c in cells.items() if "DFF" in c["type"]}

    def inputs(c):
        return (b for p, bits in c["connections"].items() if c["port_directions"][p] == "input"
                for b in bits)

    @lru_cache(None)
    def depth(bit):
        if bit not in outputs or outputs[bit] in regs:
            return 0
        return 1 + max((depth(b) for b in inputs(cells[outputs[bit]])), default=0)

    def cone(bits):
        pending, seen = list(bits), set()
        while pending:
            key = outputs.get(pending.pop())
            if key is not None and key not in regs and key not in seen:
                seen.add(key)
                pending.extend(inputs(cells[key]))
        return seen

    result = dict(cells=len(cells), flops=len(regs), kinds=Counter(c["type"] for c in cells.values()),
                  levels=max(map(depth, outputs), default=0))
    if fir:
        taps = [cone(m["netnames"][f"m{i}$product"]["bits"]) for i in range(5)]
        quant = cone(m["ports"]["data_out"]["bits"])
        union = quant.union(*taps)
        if len(union) != len(quant) + sum(map(len, taps)) or len(regs) != 52:
            raise ValueError("overlapping cones or unexpected state")
        result.update(taps=list(map(len, taps)), quant=len(quant), other=len(cells.keys() - union - regs))
    return result


def tap3(m):
    """Hash ordered logic, independent of net identifiers, up to the d3 register."""
    cells, nets = m["cells"], m["netnames"]
    drivers = {b: (k, p, i) for k, c in cells.items() for p, bits in c["connections"].items()
               if c["port_directions"][p] == "output" for i, b in enumerate(bits)}
    leaves = {b: f"d3[{i}]" for i, b in enumerate(nets["d3"]["bits"])}
    seen = set()

    def fingerprint(obj):
        return sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()

    @lru_cache(None)
    def visit(bit):
        if bit in leaves or isinstance(bit, str):
            return leaves.get(bit, bit)
        key, port, index = drivers[bit]
        seen.add(key)
        cell = cells[key]
        args = {p: [visit(b) for b in bits] for p, bits in cell["connections"].items()
                if cell["port_directions"][p] == "input"}
        return fingerprint([cell["type"], cell["parameters"], port, index, args])

    sha = fingerprint([visit(b) for b in nets["m3$product"]["bits"]])
    return dict(cells=len(seen), kinds=Counter(cells[k]["type"] for k in seen), sha256=sha)


def checkpoints(work, final):
    base = start("v", "Fir5") + "synth -top Fir5 -flatten -noabc -run :fine; " + FINE
    steps = {"pre": "", "techmap": "; techmap", "fold": "; techmap; opt_expr",
             "merge": "; techmap; opt_expr; opt_merge", "end": "; techmap; opt -fast"}
    records = {}
    for name, suffix in steps.items():
        run(work, "yosys", "-q", "-p", base + suffix + "; write_json tap.json")
        m = json.loads((work / "tap.json").read_bytes())["modules"]["Fir5"]
        records[name] = tap3(m)
    if records["end"] != tap3(final) or summary(m, True) != summary(final, True):
        raise ValueError("diagnostic sequence differs from untouched synthesis")
    return records
