"""Name observable register boundaries without assigning model timing to silicon."""
from collections import Counter
import json

from xumi_tools.coverage import require
from ..stage53db.audit import verify
from ..stage53db.library import TIMING, pinned
from ..syntax.verify_rtl import run


def inventory(text, name):
    """Account for *all* rows in one registered cell, including unused controls."""
    sections = text.split(f"CELL {name}\n")
    require(len(sections) == 2, "missing or ambiguous registered mode")
    lines = sections[-1].split("\nCELL ", 1)[0].strip().splitlines()
    actual = Counter(tuple(r.split()[:3]) for r in lines)
    data = [f"{side}[{i}]" for side in "ABCD" for i in range(16)]
    controls = [side + "HOLD" for side in "ABCD"]
    controls += [k + half for k in ("ADDSUB", "OHOLD", "OLOAD") for half in ("BOT", "TOP")]
    resets = [k + half for k in ("IRST", "ORST") for half in ("BOT", "TOP")]
    expected = Counter()
    for edge in ("posedge:", "negedge:"):
        for check in ("SETUP", "HOLD"):
            expected.update((check, edge + pin, "posedge:CLK") for pin in data + controls)
        for check in ("RECOVERY", "REMOVAL"):
            expected.update((check, edge + pin, "posedge:CLK") for pin in resets)
    outputs = [f"O[{i}]" for i in range(32)] + ["ACCUMCO", "CO", "SIGNEXTOUT"]
    expected.update(("IOPATH", "posedge:CLK", pin) for pin in outputs)
    expected.update(("IOPATH", "ADDSUBTOP", pin) for pin in ("ACCUMCO", "CO"))
    require(actual == expected, "unexpected timing arc or missing boundary constraint")
    # No implicit coverage: if PERIOD, a new arc or another constraint appears,
    # the exact inventory above fails and the data must be reviewed.
    return Counter(check for check, _, _ in actual)


def dependencies(top, name):
    """Follow fully elaborated low product word cones to the preceding registers."""
    states, operations, captures = {}, {}, set()
    clk = top["ports"]["clk"]["bits"]
    for cell in top["cells"].values():
        kind, pins = cell["type"], cell["connections"]
        if kind == "$scopeinfo":
            continue
        if kind in ("$mul", "$add"):
            for i, bit in enumerate(pins["Y"]):
                # Bits above i cannot affect result bit i for these operations.
                operations[bit] = pins["A"][:i+1] + pins["B"][:i+1]
            continue
        require(kind in ("$sdff", "$dff") and pins["CLK"] == clk
                and int(cell["parameters"]["CLK_POLARITY"], 2) == 1, "unexpected register")
        if kind == "$sdff":
            if pins["Q"][0] in top["ports"]["result"]["bits"]:
                captures.update(pins["D"])
            continue
        label, = [n.removeprefix(name + ".") for n, desc in top["netnames"].items()
                  if n.startswith(name + ".r") and set(pins["Q"]) <= set(desc["bits"])]
        require(label not in states, "ambiguous internal register")
        states[label] = pins
    src = {q: label for label, pins in states.items() for q in pins["Q"]}
    sinks = {q: d for label, pins in states.items() for q, d in zip(pins["Q"], pins["D"], strict=True)}
    require(len(captures) == 16 and captures <= src.keys(), "incomplete product capture")
    edges = set()
    visited = set()

    def walk(bit, target):
        if type(bit) is not int or (bit, target) in visited:
            return
        visited.add((bit, target))
        if bit in src:
            if target:
                edges.add((src[bit], target))
            walk(sinks[bit], src[bit])
        elif bit in operations:
            for arg in operations[bit]:
                walk(arg, target)
        else:
            require(target in ("rA", "rB"), "unexpected input to multiplier stage")

    for bit in captures:
        walk(bit, None)
    return sorted(edges)


def check(work, config, library, mode, ice, model):
    status = verify(work, library[mode], config)
    require(status["scope"] == "boundary_only", "unexpected registered timing scope")
    timing = pinned(ice / "icefuzz/timings_up5k.txt", TIMING).decode()
    records = inventory(timing, mode)
    top = json.loads((work / "net.json").read_bytes())["modules"]["Product"]
    cell, = [k for k, v in top["cells"].items() if v["type"] == "SB_MAC16"]
    # Remove the black-box declarations but retain the actual mapped pin bindings.
    (work / "raw.json").write_text(json.dumps(dict(modules=dict(Product=top))))
    (work / "model.v").write_bytes(model.read_bytes())
    run(work, "yosys", "-qp", "read_json raw.json; read_verilog -defer model.v; "
        "hierarchy -top Product; proc; flatten; opt; wreduce; opt_clean; check -assert; write_json model.json")
    design = json.loads((work / "model.json").read_bytes())["modules"]["Product"]
    edges = dependencies(design, cell)
    if config["MODE_8x8"]:
        layers = [["rA", "rB"], ["rG"]]
    elif config["PIPELINE_16x16_MULT_REG1"]:
        layers = [["rA", "rB"], ["rG", "rJ", "rK"] if config["A_SIGNED"] else ["rG"], ["rH"]]
    else:
        layers = [["rA", "rB"], ["rH"]]
    expected = sorted((a, b) for left, right in zip(layers, layers[1:]) for a in left for b in right)
    require(edges == expected, "unexplained internal stage dependency")
    return dict(boundary=status, rows=records, missing=[a + "->" + b for a, b in edges],
                minimum_period_ps=None, data_setup="uncovered", observable_stages=layers)
