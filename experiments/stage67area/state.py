"""Check all physical register D bits on complete one-step Boolean truth tables."""
from copy import deepcopy
from graphlib import TopologicalSorter
from hashlib import sha256
import re

from extensions.ihp.sg13g2.engine.dual.inventory import GATES
from extensions.ihp.sg13g2.engine.timing.sg13g2 import LIBRARY_PREFIX
from ..stage57sta.reference import CORNERS, require
from ..stage64map import DFF
from ..stage65sta.paths import columns
from . import width, TX, RX

INPUTS = ("tx_rst", "rx_rst", "offer", "freeze", "take", "lost", "give_up")
FUNCTIONS = {
    "!(A)": lambda a: ~a,
    "(A*B)": lambda a, b: a & b,
    "(A*B*C)": lambda a, b, c: a & b & c,
    "(A+B+C)": lambda a, b, c: a | b | c,
    "!(A*B)": lambda a, b: ~(a & b),
    "!(A*B*C)": lambda a, b, c: ~(a & b & c),
    "!(A*B*C*D)": lambda a, b, c, d: ~(a & b & c & d),
    "!(A+B)": lambda a, b: ~(a | b),
    "!(A+!B_N)": lambda a, b: ~a & b,
    "!(A+B+C)": lambda a, b, c: ~(a | b | c),
    "!(A+B+C+D)": lambda a, b, c, d: ~(a | b | c | d),
    "!((A1*A2)+B1)": lambda a, b, c: ~((a & b) | c),
    "!((A1+A2)*B1)": lambda a, b, c: ~((a | b) & c),
    "!((A1*A2)+(B1*B2))": lambda a, b, c, d: ~((a & b) | (c & d)),
    "(A^B)": lambda a, b: a ^ b,
}


def functions(libs, kinds):
    models = {}
    for corner in CORNERS:
        text = (libs/(LIBRARY_PREFIX+corner+".lib")).read_text()
        for kind in kinds:
            if kind == DFF:
                continue
            body = text.split("  cell ("+kind+") {")[1].split("\n  }")[0]
            formula, = re.findall(r'function : "([^"]+)";', body)
            pins = re.findall(r"[A-Z][A-Z0-9_]*", formula)
            require(pins == GATES[kind][0] and models.setdefault(kind, formula) == formula,
                    "different input order or function")
    return {k: FUNCTIONS[v] for k, v in models.items()}


def count(q, step, reset):
    a, b, c = q
    return [(a ^ step) & ~reset, (b ^ (step & a)) & ~reset, (c ^ (step & a & b)) & ~reset]


def oracle(m, s):
    # Complete state, including unreachable combinations and both synchronous clears.
    tr, rr, offer, freeze, take, lost, give = (s[p] for p in INPUTS)
    req, seen, ack, visible, prepared, done, unknown = (s[k][0] for k in
        ("request", "confirmed", "answer", "visible", "prepared", "committed", "unknown_result"))
    space = ~(req | seen)
    accept = space & ~freeze & offer
    pending = visible & ~ack
    eligible = pending & ~(lost | unknown | done)
    effect = eligible & prepared & take
    abandon = unknown & give & ~lost if m == 3 else 0
    outputs = dict(ready=[space & ~freeze], safe=[space & freeze], serial=s["issued"],
                   total=s["effects"], effect=[effect], abandoned=[abandon], uncertain=[unknown])
    tx = {"request": (req & ~seen) | accept, "xumi$confirmed$meta": ack,
          "confirmed": s["xumi$confirmed$meta"][0]}
    rx = {"xumi$visible$meta": req, "visible": s["xumi$visible$meta"][0],
          "prepared": eligible & ~(prepared & take),
          "answer": visible & (ack | (done & ~lost) | abandon),
          "committed": visible & (done | effect) & (~lost if m != 1 else -1)}
    if m != 1:
        rx["unknown_result"] = pending & (unknown | lost) & ~abandon
    state = {name: [value & ~reset] for region, reset in ((tx, tr), (rx, rr)) for name, value in region.items()}
    state.update(issued=count(s["issued"], accept, tr), effects=count(s["effects"], effect, rr))
    return outputs, state


def validate(mode, module, labels, models):
    rows = 1 << (len(labels)+len(INPUTS))
    mask = (1 << rows)-1
    bits = iter(columns(len(labels)+len(INPUTS)))
    src = {key: next(bits) for key in INPUTS}
    wires = {module["ports"][name]["bits"][0]: value for name, value in src.items()}
    wires.update({"0": 0, "1": mask})
    data = {}
    cells = module["cells"]
    for key in TX+RX:
        if key == "unknown_result" and mode == 1:
            src[key] = [0]
            continue
        src[key], data[key] = [], []
        for i in range(width(key)):
            pins = cells[labels[f"{key}[{i}]"]]["connections"]
            column = next(bits)
            wires[pins["Q"][0]] = column
            src[key].append(column)
            data[key].append(pins["D"][0])
    outputs, expected = oracle(mode, src)
    graph, gates = {}, {}
    for cell in cells.values():
        kind = cell["type"]
        if kind == DFF:
            continue
        inputs, output = GATES[kind]
        pins = cell["connections"]
        dest, = pins[output]
        graph[dest] = [pins[pin][0] for pin in inputs]
        gates[dest] = models[kind]
    for wire in TopologicalSorter(graph).static_order():
        if wire in graph:
            wires[wire] = gates[wire](*(wires[i] for i in graph[wire])) & mask
    checksum = sha256()
    for group, pins in ((outputs, {k: module["ports"][k]["bits"] for k in outputs}), (expected, data)):
        for k, want in group.items():
            for i, (value, wire) in enumerate(zip(want, pins[k], strict=True)):
                diff = (wires[wire] ^ value) & mask
                require(not diff, f"{k}[{i}] row {(diff & -diff).bit_length()-1}")
                checksum.update(wires[wire].to_bytes(rows//8, "little"))
    return dict(rows=rows, outputs=11, registers=len(labels), truth_sha256=checksum.hexdigest())


def exercise(mode, module, labels, libs):
    models = functions(libs, {c["type"] for c in module["cells"].values()})
    result = validate(mode, module, labels, models)
    faults = {}
    for sink, source in (("committed", "effects"), ("effects", "prepared")):
        altered = deepcopy(module)
        regs = altered["cells"]
        dst = regs[labels[sink+"[0]"]]["connections"]
        dst["D"] = regs[labels[source+"[0]"]]["connections"]["D"]
        try:
            validate(mode, altered, labels, models)
        except ValueError as error:
            require(str(error).startswith(sink+"[0] row "), error)
            faults[sink] = str(error)
        else:
            raise AssertionError("undetected state change")
    return dict(result, faults=faults)
