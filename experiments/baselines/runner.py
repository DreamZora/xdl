"""Common rising-edge checks. Expected values come from independent case modules."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ..axi_lite.replay import simulation
from ..rtl_map.audit import audit
from ..stage5.runner import edit
from ..stage6a.oracle import _check, _samples, _unique_object, vectors_text
from ..stage7a.runner import check_hierarchy, check_ports, invoke, success
from ..stage7d.measure import digest
from ..stage8a.small import check_cells
from ..stage8a.tracking import DIRECT, FORMATS, _contains, _locations
from ..syntax.check import packed, simulate
from ..syntax.verify_rtl import ROOT, ToolFailure, check_language, run, write_dut, yosys_read


def project(work, binary, spec, *, source_root=ROOT):
    names = []
    for source in spec.SOURCES:
        path = source_root / source
        if path.name in names:
            raise ValueError(f"duplicate project file {source}")
        (work / path.name).write_bytes(path.read_bytes())
        names.append(path.name)
    command = [binary, names[0]]
    for name in names[1:]:
        command.extend(("--lib", name))
    return command


def interface(spec, rows):
    if not rows or rows[0][0].get("rst") != 1:
        raise ValueError("a synchronous design must start with reset")
    for pins, after, before in rows:
        packed(spec.INPUTS, pins)
        packed(spec.OUTPUTS, after)
        packed(spec.OUTPUTS, before)
    domain = SimpleNamespace(clock="clk", reset="rst", active_high=True, edge="rising", async_sync=False)
    return SimpleNamespace(name=Path(spec.SOURCES[0]).stem, inputs=dict(clk=1, **spec.INPUTS),
                           outputs=spec.OUTPUTS, vectors=rows, domains={"default": domain}, latch=None)


def check_fault(proc, command, case, fault):
    index, phase, pin, want, got = fault
    detail = f"sample {index} phase={phase} signal={pin} expected={want} actual={got}"
    match = re.match(re.escape(command[1]) + r":(\d+):(\d+): E_MISMATCH: "
                     + re.escape(detail) + " inputs=", proc.stderr)
    lines = proc.stdout.splitlines()
    if not match or proc.returncode != 1 or len(lines) != index-1:
        raise ValueError(f"expected {detail}, got exit {proc.returncode} {proc.stderr[:512]}")
    _samples(case, lines)
    inputs, _ = json.JSONDecoder(object_pairs_hook=_unique_object).raw_decode(proc.stderr[match.end():])
    _check(json.dumps(inputs), case.vectors[index-1][0], "fault inputs")
    return list(map(int, match.groups()))


def mapping(work, command, spec, outputs):
    def emit(kind):
        return json.loads(success(invoke(work, command, "--emit", kind)))

    result = emit("netmap")
    check_hierarchy(result["definitions"], spec.GRAPH)
    sources = {Path(p).name: digest(work / Path(p).name) for p in spec.SOURCES}
    if result["sources"] != sources:
        raise ValueError("stale project sources")
    ir = emit("ir")
    if "definitions" not in ir:
        ir = {"definitions": {result["top"]: ir}}
    artifacts = dict(ir=ir, timing=emit("timing"), map=emit("map"), sv=outputs["sv"], v=outputs["v"])
    locations = audit(work, artifacts)
    for key, value in artifacts["map"].items():
        if key != "format":
            _contains(result[key], value, key)
    for target in DIRECT:
        locations[target] = _locations(work, result, outputs[target], target, False)
    paths = {}
    todo = [(result["top"], result["top"])]
    while todo:
        path, name = todo.pop()
        paths[path] = name
        todo.extend((f"{path}.{child}", kind) for child, kind in spec.GRAPH[name].items())
    if result["paths"] != paths:
        raise ValueError("missing or additional instance paths")
    regs = Counter()
    for name in paths.values():
        for sig in ir["definitions"][name]["signals"].values():
            if sig["role"] == "register":
                regs[sig["width"]] += 1
    return dict(sources=sources, locations=locations, children=len(paths)-1,
                registers=sum(regs.values()), state_bits=sum(w*n for w, n in regs.items()))


def replay_hw(work, case, dialect, fault):
    try:
        simulate(work, case, case.vectors, dialect, simulation_timeout=150)
    except ToolFailure as exc:
        if fault and exc.tool == "vvp":
            n, phase, pin, want, got = fault
            prefix = "before" if phase == "before" else "expected"
            width = case.outputs[pin]
            inputs = packed({k: v for k, v in case.inputs.items() if k != "clk"}, case.vectors[n-1][0])
            detail = (f"sample {n}: {pin}={got:0{width}b} "
                      f"{prefix}_{pin}={want:0{width}b} inputs={inputs}")
            if detail in str(exc):
                return
        raise
    if fault:
        raise ValueError(f"undetected {dialect} fault {fault}")


def hardware(work, spec, case, target, text, fault, bits):
    top = case.name
    if target in DIRECT:
        (work / "dut.il").write_text(text)
        read = "read_rtlil dut.il"
    else:
        write_dut(work, text, target)
        read = yosys_read(target) + "; proc"
    run(work, "yosys", "-q", "-p",
        f"{read}; hierarchy -check -top {top}; check -assert; write_json raw.json; "
        "write_verilog -noattr raw.v; "
        f"synth -top {top} -flatten -noabc; check -assert; scc -expect 0; "
        "write_json mapped.json; write_verilog -noattr mapped.v", timeout=120)
    raw = json.loads((work / "raw.json").read_text())["modules"]
    check_hierarchy(raw, spec.GRAPH, netlist=True)
    check_ports(raw[top], case.inputs, case.outputs)
    if target in DIRECT:
        primitive = [cell for module in raw.values() for cell in module["cells"].values()
                     if cell["type"] not in raw]
        check_cells(target, [cell["type"] for cell in primitive])
        if target == "gates" and any(len(p) != 1 for c in primitive for p in c["connections"].values()):
            raise ValueError("gate-level cell has a multi-bit pin")
    if not fault:
        def count(name):
            return sum(count(c["type"]) if c["type"] in raw else len(c["connections"].get("Q", []))
                       for c in raw[name]["cells"].values())
        if count(top) != bits:
            raise ValueError(f"{target}: expected {bits} register bits, got {count(top)}")
    mapped = json.loads((work / "mapped.json").read_text())["modules"][top]
    check_ports(mapped, case.inputs, case.outputs)
    cells = mapped["cells"].values()
    if any("LATCH" in c["type"] for c in cells):
        raise ValueError("unexpected latch")
    if target in DIRECT:
        check_language(work, "v", "raw")
        (work / "dut.v").write_bytes((work / "raw.v").read_bytes())
    replay_hw(work, case, "v" if target in DIRECT else target, fault)
    check_language(work, "v", "mapped")
    (work / "dut.v").write_bytes((work / "mapped.v").read_bytes())
    replay_hw(work, case, "v", fault)
    return dict(sha256=sha256(text.encode()).hexdigest(), bytes=len(text.encode()),
                cells=len(cells), flops=sum("DFF" in c["type"] for c in cells))


def execute(spec, case, binaries, quick, name=None, *, source_root=ROOT):
    with TemporaryDirectory(prefix="xumi-baseline-") as tmp:
        work = Path(tmp)
        command = project(work, binaries["interpreter"], spec, source_root=source_root)
        fault, stats = None, {}
        if name:
            file, src, replacement, fault = spec.FAULTS[name]
            path = work / file
            original = path.read_text()
            path.write_text(edit(original, src, replacement))
            index, phase, pin, want, got = fault
            if (not 1 <= index <= len(case.vectors) or phase not in ("before", "after")
                    or (index == 1 and phase == "before") or want == got
                    or case.vectors[index-1][2 if phase == "before" else 1][pin] != want):
                raise ValueError(f"invalid expected difference: {fault}")
            stats.update(source=file, line=original[:original.index(src)].count("\n")+1,
                         first_difference=fault)
        text = vectors_text(case)
        (work / "vectors.jsonl").write_text(text)
        for engine, binary in binaries.items():
            args = [binary, *command[1:]]
            if fault:
                proc = invoke(work, args, "--sim", "vectors.jsonl", "--engine", engine,
                              "--batch-size", "64", timeout=60)
                location = check_fault(proc, args, case, fault)
                if stats.setdefault("diagnostic", location) != location:
                    raise ValueError(f"{engine}: driver location differs")
            else:
                simulation(work, args, engine, case.vectors)
        if not fault:
            stats["vectors_sha256"] = sha256(text.encode()).hexdigest()
        if not quick:
            outputs = {t: success(invoke(work, command, "--emit", t)) for t in FORMATS}
            if not fault:
                stats["mapping"] = mapping(work, command, spec, outputs)
            stats["hardware"] = {}
            for target, rtl in outputs.items():
                stats["hardware"][target] = hardware(work, spec, case, target, rtl, fault,
                                                     stats.get("mapping", {}).get("state_bits"))
        return stats
