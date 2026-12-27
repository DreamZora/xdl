"""Observe pins and perturb outputs. Nothing here models DP16KD behavior."""
from collections import Counter
import json

from ..stage7d.measure import digest
from ..stage36a.audit import elaborated
from ..stage39b.shared import FULL, require, transactions, word
from ..stage39ecp.flow import run
from . import HERE
from .layout import blocks, inspect, LANES, location

MASKS = (0, FULL, 0x5555, 0xaaaa, *(1 << i for i in range(16)), *(15 << i for i in range(0, 16, 4)))
DATA = 0x1231


def affected(mask):
    """Drive only the used output pins of blocks with at least one write lane selected."""
    return sum(group for group in (0xf, 0xf0, 0xf00, 0xf000) if mask & group)


def bench(depth, variant, layout):
    template = (HERE/"edge.sv").read_text()
    wires, forces = [], []
    enable, data = {}, {}
    for name, bits in layout.items():
        cell = f"chip.\\{name} ."
        for i, bit in enumerate(bits):
            enable[bit] = cell+f"ADA{i}"
            data[bit] = cell+"DI"+LANES[i]
            wires.append(f"wire inj{bit} = injected[{bit}];")
            forces.append(f"force {cell}DO{LANES[i]} = inj{bit};")
    require(list(layout.values()) == [list(range(i, i+4)) for i in range(0, 16, 4)],
            "changed bit grouping for collision probe")
    first = f"chip.\\{next(iter(layout))} ."
    for signal, bits in [("enables", enable), ("data_pins", data),
                         ("write_row", [first+f"ADA{i}" for i in range(5, 14)]),
                         ("read_row", [first+f"ADB{i}" for i in range(5, 14)])]:
        vector = ", ".join(bits[i] for i in reversed(range(len(bits))))
        wires.append(f"wire [{len(bits)-1}:0] {signal} = {{{vector}}};")
    return (template.replace("ADDR_BITS", str((depth-1).bit_length()))
            .replace("ALWAYS_READ", str(int(variant == "forward_il")))
            .replace("// WIRES", "\n    ".join(wires))
            .replace("// FORCE", "\n        ".join(forces)))


def response(mask):
    # Each selected bit must be isolated from any RAM return, in both cycles.
    base = DATA & mask
    group = affected(mask)
    change = group & ~mask
    opposite = base | change
    unknown = "".join("x" if change >> i & 1 else str(base >> i & 1) for i in reversed(range(16)))
    return (f"M {mask:04x} {mask:04x} {base:04x} {opposite:04x} {base:04x} {base:04x} "
            f"{opposite:04x} {unknown} {opposite:04x} {opposite:04x}")


def targeted():
    """Single-address reference for the executable distributed alternative only."""
    requests = [(1, 1, 0, 0)]
    for mask in MASKS:
        requests.extend([(0, 1, 1, mask), (0, 1, 0, mask), (0, 0, 0, mask)])
    cell, q, delayed = word(13), 0, 0
    stimulus, expected = [], []
    for step, (rst, re, we, mask) in enumerate(requests, 1):
        stimulus.append(f"{rst} {re} d {we} d {DATA:x} {mask:x}")
        if step != 1:
            expected.append(f"{step} P {q:016b} {delayed:016b}")
        if we:
            cell = (cell & ~mask) | (DATA & mask)
        if not rst:
            delayed, q = q, cell if re else q
        expected.append(f"{step} S {q:016b} {delayed:016b}")
    expected.append(f"END {step}")
    return "\n".join(stimulus)+"\n", "\n".join(expected)+"\n"


def replay_extra(work):
    sub = work/"targeted"
    sub.mkdir()
    inputs, expected = targeted()
    (sub/"stimulus.txt").write_text(inputs)
    output = run(sub, "vvp", work/"distributed.vvp")
    require(output == expected, "distributed target mismatch")
    (sub/"observed.txt").write_text(output)
    return dict(inputs=digest(sub/"stimulus.txt"), output=digest(sub/"observed.txt"),
                cycles=len(inputs.splitlines()), observations=len(output.splitlines())-1)


def verify(trace, depth, variant):
    rows = iter(trace.splitlines())
    counts = Counter()
    pending = addr = 0
    for step, (_, pins) in enumerate(transactions(depth), 1):
        mask = pins["mask"] if pins["we"] and not pins["rst"] else 0
        expected = (f"W {step} {mask:04x} {pins['wdata']:04x} "
                    f"{pins['waddr']:03x} {pins['raddr']:03x}")
        observed = next(rows, "")
        require(observed == expected, f"expected {expected}, observed {observed}")
        # Write address, data and enable arrive through a flip-flop. The read
        # address is direct. Count overlaps at the edge, not at the interface.
        if pending and addr == pins["raddr"]:
            if pins["rst"]:
                counts["reset"] += 1
            elif pins["re"]:
                counts["enabled"] += 1
                if affected(pending) != pending:
                    counts["mixed_enabled"] += 1
            elif variant == "forward_il":
                counts["clocked_while_held"] += 1
            else:
                counts["gated"] += 1
        pending, addr = mask, pins["waddr"]
    examples = {}
    for mask in MASKS:
        line = next(rows, "")
        require(line == response(mask), f"expected {response(mask)}, observed {line}")
        if mask in (1, 15, 0xaaaa, FULL):
            examples[f"{mask:04x}"] = line
    for i in range(16):
        require(next(rows, "") == f"R {i} {1<<i:04x}", f"wrong read lane {i}")
    require(not list(rows), "extra edge samples")
    return dict(registered_writes_checked=step, overlaps=counts, masks=len(MASKS),
                exposed=sum(affected(m) != m for m in MASKS), examples=examples)


def probe(work, name, model, counts):
    run(work, "iverilog", "-g2012", "-s", "tb", "-I", model.parent, "-o", name+".edge.vvp",
        name+".v", "edge.sv", model)
    require(elaborated(work/(name+".edge.vvp")) == counts, "changed cells in edge probe")
    trace = run(work, "vvp", name+".edge.vvp")
    (work/(name+".edge")).write_text(trace)
    return trace


def exercise(work, model, depth, variant, layout):
    (work/"edge.sv").write_text(bench(depth, variant, layout))
    (work/"masks.txt").write_text("".join(f"{m:04x} {affected(m):04x}\n" for m in MASKS))
    tree = json.loads((work/"native.json").read_bytes())
    top = tree["modules"]["Ram"]
    counts = Counter(c["type"] for c in top["cells"].values())
    results = verify(probe(work, "native", model, counts), depth, variant)
    results["trace"] = digest(work/"native.edge")
    # Inject two independent faults in memory. Restore the INITVAL before the swap.
    name = next(n for n, group in layout.items() if 11 in group)
    p = blocks(top)[name]["parameters"]
    field, offset = location(173, layout[name].index(11))
    value = p[field]
    p[field] = f"{int(value, 2) ^ (1 << offset):0320b}"
    try:
        inspect(top, depth, variant)
    except ValueError as error:
        require("row 173 data bit 11" in str(error), str(error))
        results["bad_init"] = str(error)
    else:
        raise ValueError("undetected initial bit flip")
    p[field] = value

    pins = blocks(top)[next(iter(layout))]["connections"]
    pins["ADA0"], pins["ADA1"] = pins["ADA1"], pins["ADA0"]
    (work/"swap.json").write_text(json.dumps(tree))
    run(work, "yosys", "-qp", "read_json swap.json; hierarchy -top Ram; write_verilog -noattr swap.v")
    try:
        verify(probe(work, "swap", model, counts), depth, variant)
    except ValueError as error:
        require(str(error).startswith(f"expected W {depth+8} aaaa ") and
                f"observed W {depth+8} aaa9 " in str(error), str(error))
        results["bad_enable"] = str(error)
    else:
        raise ValueError("undetected enable swap")
    return results
