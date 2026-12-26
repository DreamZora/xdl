"""Compare each edge and the synthesized port graph to independent contracts."""
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

from ..rv32.core.oracle import GRAPH as CORE
from ..stage6a.oracle import _check, _unique_object, vectors_text
from ..stage7a.runner import check_hierarchy, check_ports, invoke, success
from ..syntax.check import simulate
from ..syntax.verify_rtl import ROOT, run, write_dut, yosys_read
from . import bridge, cpu, device, live, loop, protocol

BRIDGE = "AxiBridge$CLEAR_WORD$1025"
# The module inventory is independent of the compiler's graph and its port list.
TOPS = {
    "AxiBridge": (bridge, {"AxiBridge": {}}),
    "AxiDevice": (device, {"AxiDevice": {}}),
    "AxiLoop": (loop, {"AxiLoop": dict(bridge=BRIDGE, device="AxiDevice"),
                       BRIDGE: {}, "AxiDevice": {}}),
    "CoreAxi": (cpu, {"CoreAxi": dict(cpu="Core32", bridge=BRIDGE), BRIDGE: {}, **CORE}),
}


def prepare(work, top, binaries):
    oracle, graph = TOPS[top]
    files = {}
    for symbol in graph:
        name = symbol.split("$")[0]
        folder = "rv32" if name in CORE else "axi_lite"
        path = ROOT / "examples" / folder / f"{name}.xdl"
        data = path.read_bytes()
        (work / path.name).write_bytes(data)
        files[path.name] = sha256(data).hexdigest()
    args = [top + ".xdl"]
    for lib in sorted(set(files) - set(args)):
        args.extend(["--lib", lib])
    commands = {engine: [binary, *args] for engine, binary in binaries.items()}
    domain = SimpleNamespace(clock="clk", reset="rst", edge="rising", active_high=True,
                             async_sync=False)
    ports = SimpleNamespace(name=top, inputs=dict(clk=1, **oracle.INPUTS),
                            outputs=oracle.OUTPUTS, latch=None, domains={"default": domain})
    return commands, files, ports


def simulation(work, command, engine, rows):
    raw = success(invoke(work, command, "--sim", "vectors.jsonl", "--engine", engine,
                         "--batch-size", "64", timeout=45))
    lines = raw.splitlines()
    if len(lines) != len(rows) + 1:
        raise ValueError(f"{engine}: incomplete replay")
    observed = []
    for n, (pins, after, before) in enumerate(rows, 1):
        expected = dict(sample=n, after=after, before=before if n > 1 else None)
        _check(lines[n-1], expected, f"{engine} sample {n}")
        actual = json.loads(lines[n-1], object_pairs_hook=_unique_object)
        observed.append((pins, actual["after"], actual["before"]))
    _check(lines[-1], dict(samples=len(rows), checked=len(rows), engine=engine, status="ok"),
           f"{engine} completion")
    return observed


def synth(work, target, top):
    run(work, "yosys", "-q", "-p",
        f"{yosys_read(target)}; hierarchy -check -top {top}; proc; check -assert; "
        f"write_json hierarchy.json; synth -top {top} -flatten -noabc; "
        "check -assert; scc -expect 0; write_json cells.json; write_verilog -noattr netlist.v")
    return json.loads((work / "cells.json").read_text())["modules"][top]


def rtl_check(work, command, target, ports, rows, mapping):
    interfaces = {} if ports.name == "AxiLoop" else {"": ports.name != "AxiDevice"}
    return replay_rtl(work, command, target, ports, rows, mapping, TOPS[ports.name][1], interfaces)


def replay_rtl(work, command, target, ports, rows, mapping, graph, interfaces):
    top = ports.name
    rtl = success(invoke(work, command, "--emit", target))
    digest = sha256(rtl.encode()).hexdigest()
    if digest != mapping["outputs"][target]["sha256"]:
        raise ValueError(f"{top}: stale {target} mapping")
    write_dut(work, rtl, target)
    simulate(work, ports, rows, target)
    module = synth(work, target, top)
    hierarchy = json.loads((work / "hierarchy.json").read_text())["modules"]
    check_hierarchy(hierarchy, graph, netlist=True)
    check_ports(hierarchy[top], ports.inputs, ports.outputs)
    check_ports(module, ports.inputs, ports.outputs)
    cells = [cell["type"] for cell in module["cells"].values()]
    if any("LATCH" in kind for kind in cells):
        raise ValueError(f"{top}: unexpected latch")
    result = dict(sha256=digest, rtl_bytes=len(rtl.encode()), cells=len(cells),
                  flip_flops=sum("DFF" in kind for kind in cells))
    if interfaces:
        result["structure"] = protocol.structural_ports(module, interfaces)
    write_dut(work, (work / "netlist.v").read_text(), "v")
    simulate(work, ports, rows, "v")
    return result


def wiring(mapping):
    """Check the actual caller-side names, including legal, equal-width swaps."""
    top = mapping["top"]
    unit = mapping["definitions"][top]
    bindings = {}
    if top == "AxiLoop":
        for ch, fields in protocol.PAYLOAD.items():
            for pin in [ch + "valid", ch + "ready", *fields]:
                forward = (ch not in protocol.NEEDS) != pin.endswith("ready")
                src, dst = ("bridge", "device") if forward else ("device", "bridge")
                bindings[dst, pin] = f"{src}.{pin}"
    elif top == "CoreAxi":
        for pin in ("req_valid", "addr", "fetch", "write_en", "size_code", "strb", "rsp_ready"):
            bindings["bridge", pin] = f"cpu.{pin}"
        bindings["bridge", "req_data"] = "cpu.wdata"
        for pin in ("req_ready", "rsp_valid", "rsp_error"):
            bindings["cpu", pin] = f"bridge.{pin}"
        bindings["cpu", "rdata"] = "bridge.rsp_data"
    for (dst, port), src in bindings.items():
        pin = unit["instances"][dst]["pins"][port]
        sender, name = src.split(".")
        wire = unit["instances"][sender]["pins"][name]["wire"]
        if pin["references"] != [src] or wire != src:
            at = pin["source"]
            raise ValueError(f"{unit['source']}:{at['line']}:{at['column']}: "
                             f"{top}.{dst}.{port} expected {top}.{src}, got {pin['references']}")
    return len(bindings)


def run_top(work: Path, top, binaries):
    oracle, graph = TOPS[top]
    commands, files, ports = prepare(work, top, binaries)
    command = commands["interpreter"]
    mapping = json.loads(success(invoke(work, command, "--emit", "map")))
    bindings = wiring(mapping)
    check_hierarchy(mapping["definitions"], graph)
    if files != mapping["sources"]:
        raise ValueError(f"{top}: stale inputs")
    rows = list(oracle.vectors())
    # Append separate non-Lite EXOKAY cases to the bridge, without changing
    # its normal terminal idle edge or reusing a dangling next local request.
    normal = len(rows)
    if oracle is bridge:
        extra = list(bridge.vectors(include_reserved=True))
        rows.extend(extra[normal-1:])
    payload = vectors_text(SimpleNamespace(vectors=rows))
    (work / "vectors.jsonl").write_text(payload)
    report = dict(samples=len(rows), normal_samples=normal, files=files, bindings=bindings,
                  vectors_sha256=sha256(payload.encode()).hexdigest(), engines=[])
    for engine, cmd in commands.items():
        actual = simulation(work, cmd, engine, rows)
        if oracle is not loop:
            bus = protocol.check(actual[:normal], single=oracle is not device)
            if oracle is bridge:
                rejected = 0
                for inputs, after, before in actual[:normal]:
                    if not inputs["rst"] and inputs["req_valid"] and before["req_ready"]:
                        rejected += after["rsp_error"]
                report["local_rejections"] = rejected
                report.setdefault("paired", {})[engine] = live.replay(work, cmd, engine, live.paired)
                try:
                    protocol.check(actual, single=True)
                except ValueError as exc:
                    if "bresp: EXOKAY" not in str(exc):
                        raise
                    report["illegal_response"] = str(exc)
                else:
                    raise ValueError("accepted EXOKAY")
                protocol.check(actual, single=True, allow_exokay=True)
            report["protocol"] = bus
        if oracle is cpu:
            report["programs"] = cpu.audit(actual)
            report.setdefault("interactive", {})[engine] = live.replay(work, cmd, engine)
        report["engines"].append(engine)
    report["rtl"] = {target: rtl_check(work, command, target, ports, rows, mapping)
                     for target in ("sv", "v")}
    return report


def relocation(work, binaries):
    """Check that CLEAR_WORD is a specialization, not a hardcoded byte address."""
    cmds, _, ports = prepare(work, "AxiBridge", binaries)
    cmd = cmds["interpreter"]
    invalid = invoke(work, cmd, "-P", "CLEAR_WORD=1073741824")
    if (invalid.returncode != 1 or invalid.stdout or
            "E_CONSTRAINT: CLEAR_WORD <= 1073741823" not in invalid.stderr):
        raise ValueError("missing CLEAR_WORD range check")
    for args in cmds.values():
        args.extend(["-P", "CLEAR_WORD=1024"])
    mapping = json.loads(success(invoke(work, cmd, "--emit", "map")))
    if mapping["definitions"]["AxiBridge"]["parameters"] != {"CLEAR_WORD": 1024}:
        raise ValueError("incorrect relocated word")
    rows = list(bridge.relocated())
    (work / "vectors.jsonl").write_text(vectors_text(SimpleNamespace(vectors=rows)))
    for engine, args in cmds.items():
        protocol.check(simulation(work, args, engine, rows), single=True)
    rtl = {target: rtl_check(work, cmd, target, ports, rows, mapping) for target in ("sv", "v")}
    return dict(samples=len(rows), clear_word=1024, invalid=invalid.stderr.strip(), rtl=rtl)
