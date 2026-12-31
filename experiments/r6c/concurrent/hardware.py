"""Replay audited DmaPair rows on the four Rust exports and their synthesized netlists."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ...baselines import runner
from ...r5.hardware.paths import longest
from ...round2.enable.check import logic
from ...stage5.runner import edit
from ...stage6a.oracle import vectors_text
from ...stage7a.runner import invoke, success
from .. import INPUTS, OUTPUTS

SPEC = SimpleNamespace(
    SOURCES=("examples/dma/DmaPair.xdl", "examples/dma/DmaPlan.xdl"),
    INPUTS=INPUTS, OUTPUTS=OUTPUTS,
    GRAPH={"DmaPair": dict.fromkeys(("check", "first", "second"), "DmaPlan"), "DmaPlan": {}},
)


def output_cones(top, ids):
    """Trace all status and channel bits back to constants or synchronous state."""
    ports = top["ports"]
    for pin in ("arid", "awid"):
        bit, = ports[pin]["bits"]
        if (ids == 1 and bit != "0") or (ids == 2 and type(bit) is not int):
            raise ValueError(f"IDS={ids}: unexpected {pin} driver {bit}")

    inputs = {b: name for name, p in ports.items() if p["direction"] == "input" for b in p["bits"]}
    state, sources = set(), {}
    for cell in top["cells"].values():
        kind, pins = cell["type"], cell["connections"]
        if kind == "$scopeinfo":
            continue
        if any(len(bits) != 1 for bits in pins.values()):
            raise ValueError(f"multi-bit cell in synthesized design: {kind}")
        if "DFF" in kind:
            if kind not in ("$_SDFFE_PP0P_", "$_SDFF_PP0_") or pins["C"] != ports["clk"]["bits"]:
                raise ValueError(f"unexpected state primitive or clock: {kind}")
            state.add(pins["Q"][0])
        else:
            sources[pins["Y"][0]] = [v[0] for pin, v in pins.items() if pin != "Y"]

    # Yosys has already ruled out combinational cycles. Include direct aliases.
    checked = {"0", "1"} | state
    for name, port in ports.items():
        if port["direction"] != "output":
            continue
        stack = list(port["bits"])
        while stack:
            bit = stack.pop()
            if bit in checked:
                continue
            if bit in inputs:
                raise ValueError(f"combinational path {inputs[bit]} -> {name}")
            if bit not in sources:
                raise ValueError(f"{name}: unaccounted driver {bit}")
            checked.add(bit)
            stack.extend(sources[bit])
    return state


def buffer_bits(top, state):
    """Read the actual Q aliases for two four-word read buffers."""
    used = set()
    for slot in ("a", "b"):
        for beat in range(4):
            name = f"{slot}{beat}"
            bits = set(top["netnames"].get(name, {}).get("bits", ()))
            if len(bits) != 32 or not bits <= state or bits & used:
                raise ValueError(f"{name}: missing or aliased read buffer state")
            used.update(bits)
    return len(used)


def summarize(top, ids, stats):
    cells = top["cells"].values()
    gates = logic(cells)
    state = output_cones(top, ids)
    if (len(state) != stats["flops"]
            or stats["cells"] != len(state) + gates["combinational"] + gates["metadata"]):
        raise ValueError("unaccounted mapped cells")
    path = longest(top)
    if sum(path["gates"].values()) != gates["depth"]:
        raise ValueError("logic depth has no matching path")
    return dict(**stats, **gates, path=path, buffer_bits=buffer_bits(top, state), input_output_paths=0)


# The turnaround job makes each collision happen exactly once. The first edit
# loses the R handshake immediately, the second loses the accepted AW in state.
FAULTS = {
    "rlast_during_ar": ("drive rready = ready_r",
                        "drive rready = ready_r & !(take_ar & rvalid & rlast)",
                        (109, "before", "rready", 1, 0)),
    "aw_during_b": ("aw1 | (aw0 & take_aw)", "aw1 | (aw0 & take_aw & !accept0)",
                    (119, "after", "awvalid", 0, 1)),
}


def mutations(work, command, case, ids):
    path = work / "DmaPair.xdl"
    original = path.read_text()
    result = {}
    try:
        for name, (old, new, difference) in FAULTS.items():
            path.write_text(edit(original, old, new))
            hashes = {}
            for fmt in runner.FORMATS:
                try:
                    text = success(invoke(work, command, "--emit", fmt))
                    # The shared replay checks both the original and the synthesized
                    # hardware against the same phase, pin, values and input word.
                    stats = runner.hardware(work, SPEC, case, fmt, text, difference, None)
                    hashes[fmt] = stats["sha256"]
                except Exception as exc:
                    raise RuntimeError(f"DmaPair IDS={ids} {name} {fmt}: {exc}") from exc
            result[name] = dict(first_difference=list(difference), sha256=hashes)
    finally:
        path.write_text(original)
    return result


def replay(compiler: Path, ids: int, rows: list[tuple[dict, dict, dict]]) -> dict:
    """Use one isolated source snapshot. Skip only the sample before the first reset."""
    if type(ids) is not int or ids not in (1, 2):
        raise ValueError("expected IDS=1 or IDS=2")
    case = runner.interface(SPEC, rows)
    vectors = sha256(vectors_text(case).encode()).hexdigest()
    from ...example_history import ROOT as HISTORY
    with TemporaryDirectory(prefix=f"xumi-dma-pair-{ids}-") as tmp:
        work = Path(tmp)
        command = runner.project(work, compiler.resolve(strict=True), SPEC, source_root=HISTORY)
        command.extend(("-P", f"IDS={ids}"))
        code = {fmt: success(invoke(work, command, "--emit", fmt)) for fmt in runner.FORMATS}
        mapping = runner.mapping(work, command, SPEC, code)
        if (mapping["registers"], mapping["state_bits"]) != (28, 373):
            raise ValueError("unexpected DmaPair register inventory")
        targets = {}
        for fmt, text in code.items():
            try:
                stats = runner.hardware(work, SPEC, case, fmt, text, None, mapping["state_bits"])
                top = json.loads((work / "mapped.json").read_bytes())["modules"][case.name]
                targets[fmt] = summarize(top, ids, stats)
            except Exception as exc:
                raise RuntimeError(f"DmaPair IDS={ids} {fmt}: {exc}") from exc
        faults = mutations(work, command, case, ids)
    return dict(mapping=mapping, targets=targets, samples=len(rows), vectors_sha256=vectors,
                faults=faults)
