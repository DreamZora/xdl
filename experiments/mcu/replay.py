"""Check actual firmware, source inventory, mappings and pin-level execution."""
from hashlib import sha256
import json
from types import SimpleNamespace

from ..axi_lite.replay import simulation, replay_rtl
from ..stage6a.oracle import vectors_text
from ..stage7a.runner import check_hierarchy, invoke, success
from . import bridge, firmware, generate, system


def leaf(work, unit, *, directory="mcu", sources=None):
    top = next(iter(unit.GRAPH))
    domain = SimpleNamespace(clock="clk", reset="rst", edge="rising", active_high=True,
                             async_sync=False)
    ports = SimpleNamespace(name=top, inputs=dict(clk=1, **unit.INPUTS), outputs=unit.OUTPUTS,
                            latch=None, domains={"default": domain})
    paths = {"Fifo2": "fifo2/next", "UartTx": "uart/UartTx", "AxiInbox": "interconnect/AxiInbox"}
    for key in unit.GRAPH:
        name = key.split("$")[0]
        if sources and name in sources:
            (work / (name + ".xdl")).write_text(sources[name])
            continue
        path = generate.EXAMPLES / (paths.get(name, directory+"/"+name) + ".xdl")
        (work / (name + ".xdl")).write_bytes(path.read_bytes())
    return ports, unit.GRAPH, {"": False} if unit is bridge else {}


def project(work, name):
    generate.materialize(work, name)
    return verify_project(work, name, system.design(name))


def verify_project(work, name, design, *, firmware_source="poll.S", firmware_options=None):
    meta = json.loads((work / "project.json").read_text())
    ports, graph, links = design
    libraries = sorted({n.split("$")[0] for n in graph if n != "Mcu"})
    base = 0x2000 if name == "moved" else 0x1000
    windows = [("ROM", 0x80000000, 1024), ("RAM", 0x80000400, 1024), ("IO", base, 4096)]
    addresses = {p: base+16*i for i, p in enumerate(list(graph["Mcu"])[2:])}
    expected = dict(version=1, top="Mcu", libraries=libraries, masters=2, policy="rr",
                    clock="clk", reset="rst", apb=addresses,
                    windows=[dict(name=k, base=v, size=s) for k, v, s in windows],
                    firmware=dict(full=name != "basic", io_page=base >> 12, source=firmware_source,
                                  entry=firmware.BASE, exit=firmware.EXIT, linker="link.ld",
                                  **(firmware_options or {})))
    if meta.pop("sources") != files(work) or meta != expected:
        raise ValueError(f"{name}: inconsistent source or address manifest")
    header = (work / "addresses.h").read_text().splitlines()
    macros = [f"#define XUMI_{k}_{field} {value}" for k, start, size in windows
              for field, value in (("BASE", f"0x{start:08x}u"), ("SIZE", f"{size}u"))]
    macros.extend(f"#define XUMI_{k.upper()}_BASE 0x{addr:08x}u" for k, addr in addresses.items())
    if header != ["#ifndef XUMI_MAP_H", "#define XUMI_MAP_H", *macros, "#endif"]:
        raise ValueError(f"{name}: invalid firmware macros")
    return ports, graph, links


def files(work, *, suffix=".xdl"):
    return {p.name: sha256(p.read_bytes()).hexdigest() for p in work.glob("*" + suffix)}


def command(work, top, *, suffix=".xdl"):
    args = [top + suffix]
    for p in sorted(work.glob("*" + suffix)):
        if p.stem != top:
            args += ["--lib", p.name]
    return args


def run(work, binaries, design, rows, *, quick=False, audit=None):
    ports, graph, links = design
    args = command(work, ports.name)
    cmd = [binaries["interpreter"], *args]
    mapping = json.loads(success(invoke(work, cmd, "--emit", "map")))
    check_hierarchy(mapping["definitions"], graph)
    if mapping["top"] != ports.name or mapping["sources"] != files(work):
        raise ValueError(f"{ports.name}: stale inputs")
    payload = vectors_text(SimpleNamespace(vectors=rows))
    (work / "vectors.jsonl").write_text(payload)
    report = dict(samples=len(rows), children=len(mapping["paths"])-1,
                  sources=mapping["sources"], engines=list(binaries),
                  vectors_sha256=sha256(payload.encode()).hexdigest())
    for engine, binary in binaries.items():
        observed = simulation(work, [binary, *args], engine, rows)
        if audit:
            checked = audit(observed)
            if checked != report.setdefault("observations", checked):
                raise ValueError(f"{ports.name}: event mismatch in {engine}")
    if not quick:
        report["rtl"] = {k: replay_rtl(work, cmd, k, ports, rows, mapping, graph, links)
                         for k in ("sv", "v")}
    return report, mapping
