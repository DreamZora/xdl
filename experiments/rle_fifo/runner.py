"""One independent build per case. All paths must agree up to the fixed first difference."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ..axi_lite.replay import simulation
from ..baselines import rle
from ..baselines.runner import check_fault, interface, mapping, project, replay_hw
from ..stage5.runner import edit
from ..stage6a.oracle import vectors_text
from ..stage7a.runner import check_hierarchy, check_ports, invoke, success
from ..stage8a.small import check_cells
from ..stage8b.hardware.audit import direct, flops, mapped, shape, state_bits
from ..stage8b.storage.oracle import Case
from ..syntax.verify_rtl import check_language, run, write_dut, yosys_read
from .oracle import audit, suite

TARGETS = ("sv", "v", "rtlil", "gates")
WRAPPER = "examples/rle_fifo/BufferedRle.xum"
# The short pair of identical frames does not expose the boundary mutation
# after adding a FIFO. Six adjacent one-byte frames force both queues full.
DIFFERENCES = {
    "drop_last": {0: (2, "after", "valid_out", 1, 0),
                  1: (3, "after", "valid_out", 1, 0),
                  3: (3, "after", "valid_out", 1, 0)},
    "duplicate": {0: (14, "after", "data_out", 255, 128),
                  1: (3, "after", "ready_in", 1, 0),
                  3: (6, "before", "ready_in", 1, 0)},
    "wrap": {0: (1054, "after", "valid_out", 1, 0),
             1: (3559, "after", "ready_in", 0, 1),
             3: (4068, "after", "ready_in", 0, 1)},
    "merge_frames": {0: (3, "after", "ready_in", 0, 1),
                     1: (4584, "after", "ready_in", 0, 1),
                     3: (4078, "after", "ready_in", 0, 1)},
    "flag_bypass": {1: (2, "after", "last_out", 0, 1),
                    3: (2, "after", "last_out", 0, 1)},
    "advance_blocked": {1: (4, "after", "valid_out", 1, 0),
                        3: (5, "after", "valid_out", 1, 0)},
}
EXTRA = {
    "wrap": ("Rle.xum", "(count0 != MAX_RUN)", "(count0 != 0)"),
    "flag_bypass": ("BufferedRle.xum", "drive last_out = front.last", "drive last_out = encoder.last_out"),
    "advance_blocked": ("fifo.xum", "let pop = valid & ready_out", "let pop = valid"),
}


def spec(depth):
    if not depth:
        return rle
    fifo = f"Fifo$W$17$D${depth}"
    graph = {"BufferedRle": dict(encoder="Rle", queue=fifo), "Rle": {}, fifo: {}}
    files = (WRAPPER, *rle.SOURCES, "examples/storage/fifo.xum")
    return SimpleNamespace(SOURCES=files, GRAPH=graph, INPUTS=rle.INPUTS, OUTPUTS=rle.OUTPUTS)


def inspect(raw, case, target, depth):
    graph = spec(depth).GRAPH
    check_hierarchy(raw, graph, netlist=True)
    check_ports(raw[case.name], case.inputs, case.outputs)
    check_ports(raw["Rle"], case.inputs, case.outputs)
    if flops(raw["Rle"]["cells"].values()) != 34:
        raise ValueError("encoder storage changed")
    if depth:
        queue = graph[case.name]["queue"]
        memory = Case("fifo", 17, depth)
        inputs, outputs = memory.ports
        check_ports(raw[queue], dict(clk=1, **inputs), outputs)
        if target in ("rtlil", "gates"):
            direct(memory, target, raw[queue])
        elif shape(memory, raw[queue]):
            raise ValueError("FIFO read must be combinational")
        if flops(raw[case.name]["cells"].values()):
            raise ValueError("wrapper has extra state")
    if target in ("rtlil", "gates"):
        check_cells(target, [c["type"] for c in raw["Rle"]["cells"].values()])
        if depth and set(raw[case.name]["cells"]) != {"encoder", "queue"}:
            raise ValueError("expected only two children and wires")


def pointer_bits(module):
    """Identify distinct Q bits, excluding feeds that alias a pointer or a constant."""
    ff = {q for cell in module["cells"].values() if "DFF" in cell["type"]
          for q in cell["connections"]["Q"]}

    def find(name):
        return set(module["netnames"].get(name, {}).get("bits", [])) & ff

    head, tail = find("queue.head"), find("queue.tail")
    extra = find(r"$\queue.cells$rdreg[0]$q") - head - tail
    return dict(head=len(head), tail=len(tail), extra_read_address=len(extra))


def hardware(work, case, depth, target, text, fault):
    top = case.name
    if target in ("v", "sv"):
        write_dut(work, text, target)
        read = yosys_read(target) + "; proc"
        collect = "memory_share; memory_collect; opt_clean"
    else:
        (work / "dut.il").write_text(text)
        read = "read_rtlil dut.il"
        collect = "write_verilog -noattr dut.v"
    run(work, "yosys", "-q", "-p",
        f"{read}; hierarchy -check -top {top}; check -assert; design -save original; "
        f"{collect}; write_json raw.json; design -load original; "
        f"synth -top {top} -flatten -noabc; check -assert; scc -expect 0; "
        "select -assert-none t:$mem*; write_json mapped.json; write_verilog -noattr mapped.v")
    if not fault:
        inspect(json.loads((work / "raw.json").read_text())["modules"], case, target, depth)
    module = json.loads((work / "mapped.json").read_text())["modules"][top]
    check_ports(module, case.inputs, case.outputs)
    # Yosys keeps flattened hierarchy metadata alongside actual cells.
    counts = mapped(dict(cells={n: c for n, c in module["cells"].items()
                                if c["type"] != "$scopeinfo"}))
    if depth:
        counts["pointers"] = pointer_bits(module)
    if target in ("rtlil", "gates"):
        check_language(work, "v")
    replay_hw(work, case, "sv" if target == "sv" else "v", fault)
    check_language(work, "v", "mapped")
    (work / "dut.v").write_bytes((work / "mapped.v").read_bytes())
    replay_hw(work, case, "v", fault)
    return dict(bytes=len(text.encode()), sha256=sha256(text.encode()).hexdigest(), **counts)


def verify(binary, depth, name=None, quick=False):
    circuit = spec(depth)
    rows, phases = suite(depth)
    case = interface(circuit, rows)
    text = vectors_text(case)
    fault, stats = None, {}
    with TemporaryDirectory(prefix="xumi-rle-fifo-") as tmp:
        work = Path(tmp)
        command = project(work, binary, circuit)
        if depth:
            command += ["-P", f"D={depth}"]
        (work / "vectors.jsonl").write_text(text)
        if name:
            file, old, new = EXTRA[name] if name in EXTRA else rle.FAULTS[name][:3]
            source = (work / file).read_text()
            (work / file).write_text(edit(source, old, new))
            fault = DIFFERENCES[name][depth]
            proc = invoke(work, command, "--sim", "vectors.jsonl", timeout=60)
            location = check_fault(proc, command, case, fault)
            stats.update(source=file, line=source[:source.index(old)].count("\n")+1,
                         first_difference=fault, diagnostic=location)
        else:
            actual = simulation(work, command, "interpreter", rows)
            offset = 0
            for expected in phases.values():
                count = expected["edges"]
                if audit(actual[offset:offset+count], depth) != expected:
                    raise ValueError("handshake audit changed")
                offset += count
            stats.update(phases=phases, edges=len(rows), vectors_sha256=sha256(text.encode()).hexdigest())
        if not quick:
            outputs = {t: success(invoke(work, command, "--emit", t)) for t in TARGETS}
            if not fault:
                meta = mapping(work, command, circuit, outputs)
                state = 34 + (state_bits(Case("fifo", 17, depth)) if depth else 0)
                if meta.pop("state_bits") + depth * 17 != state:
                    raise ValueError("source register and memory count changed")
                stats.update(mapping=meta, state_bits=state, array_bits=depth * 17)
            traces = {t: hardware(work, case, depth, t, rtl, fault) for t, rtl in outputs.items()}
            if not fault:
                stats["hardware"] = traces
    return stats
