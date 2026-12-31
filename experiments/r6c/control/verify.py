"""Check same-edge isolation at every mapped pin, including the engine."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...axi_lite import protocol
from ...baselines import runner
from ...round2.enable.check import logic
from ...stage7a.runner import invoke, success
from .vectors import B

# first bad sample (1-based), edge, signal, expected, observed
MUTATIONS = {
    "early_b": ("next pending_b = pair |", "next pending_b = take_aw |",
                (2, "after", "wready", 1, 0)),
    "forget_aw": ("have_aw ? saved_addr : awaddr", "awaddr", (3, "after", "bresp", 0, 2)),
    "forget_w": ("have_w ? saved_word : wdata", "wdata", (7, "after", "dst", B, 0)),
    "forget_mask": ("have_w ? saved_full : (wstrb == 15)", "(wstrb == 15)",
                    (7, "after", "bresp", 0, 2)),
    "collision": ("(araddr == DEST) ? destination", "(araddr == DEST) ? word",
                  (7, "after", "rdata", 0, B)),
    "direct_start": ("drive start = launch", "drive start = commit & begin_copy",
                     (11, "before", "start", 0, 1)),
    "repeat_start": ("next launch = commit & begin_copy",
                     "next launch = (commit & begin_copy) | (launch & !bready)",
                     (12, "after", "start", 0, 1)),
    "ignore_busy": ("full & !busy &", "full &", (16, "after", "bresp", 2, 0)),
    "repeat_done": ("& !done & !error", "& !error", (18, "after", "bresp", 2, 0)),
    "repeat_error": ("& !done & !error", "& !done", (29, "after", "bresp", 2, 0)),
    "allow_partial": ("full & !busy", "!busy", (25, "after", "bresp", 2, 0)),
    "swapped_status": ("cat(error, cat(done, busy))", "cat(busy, cat(done, error))",
                       (14, "after", "rdata", 1, 4)),
}
FAULTS = {name: ("DmaControl.xum", *case) for name, case in MUTATIONS.items()}


def isolated(module):
    """Work backwards from every output and stop at clocked Q or a constant."""
    inputs, outputs, driven = {}, {}, {}
    for name, port in module["ports"].items():
        pins = inputs if port["direction"] == "input" else outputs
        for i, bit in enumerate(port["bits"]):
            pins[name, i] = bit
    for cell in module["cells"].values():
        ports = cell["connections"]
        if protocol._REGISTER.fullmatch(cell["type"]):
            driven[ports["Q"][0]] = ()
        else:
            out, = ports["Y"]
            driven[out] = tuple(b for k, bits in ports.items() if k != "Y" for b in bits)
    sources = {bit: f"{name}[{i}]" for (name, i), bit in inputs.items()}
    for (name, i), output in outputs.items():
        pending = [output]
        seen = set()
        while pending:
            bit = pending.pop()
            if bit in seen or bit in ("0", "1"):
                continue
            seen.add(bit)
            if bit in sources:
                raise ValueError(f"combinational path: {sources[bit]} -> {name}[{i}]")
            if bit not in driven:
                raise ValueError(f"unknown driver: {name}[{i}]")
            pending.extend(driven[bit])
    return dict(inputs=len(inputs), outputs=len(outputs), paths=0)


def hardware(spec, case, binary):
    with TemporaryDirectory(prefix="xumi-control-") as tmp:
        work = Path(tmp)
        command = runner.project(work, binary, spec)
        outputs = {target: success(invoke(work, command, "--emit", target)) for target in runner.FORMATS}
        mapping = runner.mapping(work, command, spec, outputs)
        records = {}
        for target, design in outputs.items():
            entry = runner.hardware(work, spec, case, target, design, None, mapping["state_bits"])
            module = json.loads((work / "mapped.json").read_text())["modules"][case.name]
            entry.update(logic(module["cells"].values()))
            entry["axi"] = protocol.structural(module, master=False)
            entry["all"] = isolated(module)
            if entry["axi"]["registers"] != entry["flops"]:
                raise ValueError("unclassified registers")
            records[target] = entry
    return dict(mapping=mapping, hardware=records)
