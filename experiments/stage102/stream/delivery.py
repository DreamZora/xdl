"""Inspect real hierarchy and replay all four outputs through the stage-8c bench."""

from collections import Counter
import json
from types import SimpleNamespace

from experiments.stage7a.runner import check_hierarchy, invoke, success
from experiments.stage8c import bench
from experiments.stage8c.hardware import FILES, replay
from experiments.stage8c.structure import require
from .trace import CASES


def emit(work, cmd, target):
    return json.loads(success(invoke(work, cmd, "--emit", target)))


def interface(tag):
    return SimpleNamespace(
        top="monitor", name="monitor",
        inputs=dict(clk_a=1, clk_b=1, clk_tx=1, rst_n=1, clear_a=1, clear_b=1, clear_tx=1,
                    valid_a=1, valid_b=1, seq_a=16, seq_b=16, data_a=8, data_b=8, ready_tx=1),
        outputs=dict(data_tx=8, last_tx=1, prior_tx=tag, ready_a=1, ready_b=1,
                     sent_tx=16, seq_tx=16, source_tx=1, valid_tx=1))


def inspect(work, cmd, case, tag):
    bins, depth = CASES[case]
    design = interface(tag)
    graph = emit(work, cmd[:cmd.index("-P")], "source-graph")
    bindings = {b["key"]: b["path"] for b in graph["bindings"]}
    require(bindings == {"telemetry.capture": "sensor/telemetry/capture.xum",
                         "transit.queue": "link/transit/queue.xum",
                         "framing.codec": "wire/framing/codec.xum"}, bindings)
    files = {f["path"] for f in graph["files"]}
    require(files == {str(f.relative_to(work)) for f in work.rglob("*.xum")}, files)

    ir = emit(work, cmd, "ir")
    modules = ir["definitions"]
    sampler = f"telemetry$capture$$sampler$BINS${bins}$D${depth}$T${tag}"
    counter = f"telemetry$capture$$bucket$T${tag}"
    fifo = f"transit$queue$$crossing$W${24 + tag}$D${depth}"
    encoder = f"framing$codec$$encoder$T${tag}"
    escape = "framing$codec$$escape_byte"
    expected = {"monitor": dict(left=sampler, right=sampler, wire_out=encoder),
                sampler: {"fifo": fifo, **{f"bin$gen${i}": counter for i in range(bins)}},
                encoder: {"enc": escape}, escape: {}, fifo: {}, counter: {}}
    check_hierarchy(modules, expected)
    for key, expected_pins in (("inputs", design.inputs), ("outputs", design.outputs)):
        pins = modules["monitor"]["signature"][key]
        require({p: spec["width"] for p, spec in pins.items()} == expected_pins, pins)

    counts = Counter()

    def visit(name, path):
        unit = modules[name]
        counts["nodes"] += len(unit["nodes"])
        counts["signals"] += len(unit["signals"])
        counts["register_bits"] += sum(s["width"] for s in unit["signals"].values()
                                       if s["role"] == "register")
        counts["memory_bits"] += sum(m["width"] * m["depth"]
                                     for m in unit.get("memories", {}).values())
        for inst, details in unit.get("instances", {}).items():
            child = f"{path}.{inst}"
            counts["paths"] += 1
            counts["path_bytes"] += len(child.encode())
            counts["depth"] = max(counts["depth"], child.count("."))
            visit(details["definition"], child)

    visit(ir["top"], ir["top"])
    counts.update(files=len(files), lines=sum(len((work / f).read_text().splitlines()) for f in files),
                  definitions=len(modules), roots=len(bindings), clocks=len(modules["monitor"]["domains"]))
    # Parent async_sync release stages are added by the backend and not IR registers.
    require(counts["paths"] == 2 * bins + 6 and counts["memory_bits"] == 2 * depth * (24 + tag), counts)
    expected_state = 2 * bins * tag + 2 * (8 * depth.bit_length() + 4) + (43 + tag)
    require(counts["register_bits"] == expected_state, counts)
    return counts


def mapped_cost(top, shape):
    # Two release stages per clock. The binary and reflected Gray pointers share
    # their top bit at each port; verify that actual merged net before accounting.
    nets = top["netnames"]
    release = {bit for domain in ("a", "b", "tx")
               for bit in nets[f"xumi${domain}$release"]["bits"]}
    require(len(release) == 6, "missing or shared reset release stages")
    shared = set()
    for source in ("left", "right"):
        for op in ("r", "w"):
            base = f"{source}.fifo.records${op}"
            binary = nets[base + "bin"]["bits"]
            gray = nets[base + "gray"]["bits"]
            require(binary[-1] == gray[-1], f"{base}: expected shared pointer MSB")
            shared.add(binary[-1])
    require(len(shared) == 4, "pointer state alias")
    cells, loads = Counter(), Counter()
    for cell in top["cells"].values():
        if cell["type"] == "$scopeinfo":
            continue
        cells[cell["type"]] += 1
        for pin, bits in cell["connections"].items():
            if cell["port_directions"][pin] == "input":
                loads.update(bit for bit in bits if isinstance(bit, int))
    ff = sum(v for k, v in cells.items() if "DFF" in k)
    require(ff == shape["register_bits"] + shape["memory_bits"] + len(release) - len(shared), ff)
    return dict(cells=sum(cells.values()), ff=ff, max_pin_load=max(loads.values()))


def deliver(work, cmd, design, events, shape):
    verify = ["--verify-map", "map.json"]
    for fmt, name in FILES.items():
        success(invoke(work, cmd, "--emit", fmt, "-o", name))
        verify.extend([f"--verify-{fmt}", name])
    report = json.loads(success(invoke(work, cmd, *verify)))
    require(report == dict(ok=True, top=design.top, verified=["map", *sorted(FILES)]), report)

    bench.prepare(work, design, events)
    results = {}
    for fmt in FILES:
        replay(work, design, events, fmt)
        top = json.loads((work / "mapped.json").read_text())["modules"][design.top]
        results[fmt] = dict(raw_events=len(events), synthesized_events=len(events),
                            **mapped_cost(top, shape))
    return results
