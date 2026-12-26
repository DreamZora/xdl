"""Audit both Rust direct outputs with independent vectors and Yosys proofs."""
from collections import Counter
from hashlib import sha256
import json

from ..stage7a.runner import check_ports
from ..syntax import suite, verilog_probes
from ..syntax.ir import width
from ..syntax.verify_rtl import ROOT


# The common inventory and interrupt system are rising-edge, synchronous,
# active-high-reset designs. Do not admit other state cells by prefix.
ALLOWED = {
    "rtlil": frozenset("$add $sub $and $or $xor $not $lt $le $gt $ge $eq $ne $mux $sdff".split()),
    "gates": frozenset("$_AND_ $_OR_ $_XOR_ $_NOT_ $_MUX_ $_SDFF_PP0_ $_SDFF_PP1_".split()),
}
VECTORS = "09f0a5be24f2e0daebf055ef4f76fa4c9c1b306a9e23a15e5214baf13d565335"


def check_cells(target, kinds):
    """Check raw cell types after the caller separates any expected user instances."""
    unknown = set(kinds) - ALLOWED[target]
    if unknown:
        raise ValueError(f"{target}: unsupported cells {sorted(unknown)}")


def structure(target, design, modules):
    if set(modules) != {design.name}:
        raise ValueError(f"{target}: expected only {design.name}, got {sorted(modules)}")
    module = modules[design.name]
    inputs = {key: width(value) for key, value in design.inputs.items()}
    outputs = {key: width(value) for key, value in design.outputs.items()}
    check_ports(module, inputs, outputs)
    cells = module["cells"].values()
    kinds = Counter(cell["type"] for cell in cells)
    check_cells(target, kinds)
    if target == "gates" and any(len(bits) != 1 for cell in cells
                                for bits in cell["connections"].values()):
        raise ValueError("multi-bit gate pin")
    state = sum(len(cell["connections"].get("Q", ())) for cell in cells)
    expected = sum(map(width, design.registers.values()))
    if state != expected:
        raise ValueError(f"{target}: expected {expected} register bits, got {state}")
    return dict(cells=dict(kinds), state_bits=state)


def inventory():
    cases = list(suite.cases(("next",)))
    data = json.dumps(cases, sort_keys=True, separators=(",", ":"))
    if sha256(data.encode()).hexdigest() != VECTORS:
        raise ValueError("reference configurations or vectors changed")
    return cases


def nested():
    for w in (1, 2, 8, 33, 65):
        yield "sizing", dict(W=w), list(verilog_probes.vectors(w))


def source(name):
    if name == "sizing":
        return verilog_probes.SIZING
    return (ROOT / "examples" / name / "next.xdl").read_text()
