"""Compile the generated project and compare all externally visible bits."""
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

from ..axi_lite.cpu import OUTPUTS as CPU_OUTPUTS
from ..axi_lite.replay import TOPS, replay_rtl, simulation
from ..stage6a.oracle import vectors_text
from ..stage7a.runner import check_hierarchy, invoke, success
from . import banks, cpu, traffic
from .generate import materialize
from .model import DEVICE, MASTER

CASES = (*traffic.CASES, "cpu", "banks47", "banks48", "banks49")


def design(name):
    """Handwritten inventory. Do not derive expectations from the generator."""
    system = name == "cpu"
    count = int(name[5:]) if name.startswith("banks") else 0
    masters = 1 if name == "single" else 2
    targets = 0 if count else (1 if masters == 1 else 3)
    grant = "BusGrant$MODE$2" if name == "fixed" else "BusGrant$MODE$1"
    graph = {"Fabric": dict(arb=grant, **{f"box{i}": "AxiInbox" for i in range(masters)}),
             grant: {}, "AxiInbox": {}}
    links = {f"m{i}_": False for i in range(int(system), masters)}
    links.update({f"s{i}_": True for i in range(targets)})
    inputs, outputs = dict(clk=1, rst=1), {}
    for prefix, master in links.items():
        inputs.update({prefix+p: w for p, w in (DEVICE if master else MASTER).items()})
        outputs.update({prefix+p: w for p, w in (MASTER if master else DEVICE).items()})
    top = "Fabric"
    if system:
        top = "CoreFabric"
        graph.update(TOPS["CoreAxi"][1])
        graph[top] = dict(core="CoreAxi", fabric="Fabric")
        # Match the DUT declaration order for first-error reporting when
        # several AXI pins change on the same edge.
        monitors = {f"m0_{p}": w for p, w in (MASTER | DEVICE).items()}
        outputs = monitors | {p: CPU_OUTPUTS[p] for p in cpu.TRACE} | outputs
    if count:
        top = "BankFabric"
        graph[top] = dict(fabric="Fabric", **{f"b{i}": "Bank" for i in range(count)})
        graph["Bank"] = {"device": "AxiDevice"}
        graph["AxiDevice"] = {}
    domain = SimpleNamespace(clock="clk", reset="rst", edge="rising", active_high=True,
                             async_sync=False)
    ports = SimpleNamespace(name=top, inputs=inputs, outputs=outputs,
                            latch=None, domains={"default": domain})
    return ports, graph, links


def binding_check(name, mapping):
    """Require exact instance/field identity, even if a wrong route is well typed."""
    top = mapping["top"]
    defs = mapping["definitions"]
    expected = {}
    for i in range(1 if name == "single" else 2):
        for pin in MASTER:
            expected["Fabric", f"box{i}", pin] = f"m{i}_{pin}"
    if top == "CoreFabric":
        for pin in MASTER:
            expected[top, "fabric", "m0_"+pin] = "core."+pin
        for pin in DEVICE:
            expected[top, "core", pin] = "fabric.m0_"+pin
    if top == "BankFabric":
        for i in range(int(name[5:])):
            for pin in MASTER:
                expected[top, f"b{i}", pin] = f"fabric.s{i}_{pin}"
            for pin in DEVICE:
                expected[top, "fabric", f"s{i}_{pin}"] = f"b{i}.{pin}"
    for (module, child, key), want in expected.items():
        unit = defs[module]
        binding = unit["instances"][child]["pins"][key]
        if binding["references"] != [want]:
            pos = binding["actual"]
            path = top if module == top else top + ".fabric"
            raise ValueError(f"{unit['source']}:{pos['line']}:{pos['column']} "
                             f"{path}.{child}.{key} expected {path}.{want}, got {binding['references']}")
    return len(expected)


def vectors(name):
    if name == "cpu":
        return cpu.suite()
    if name.startswith("banks"):
        return banks.suite(int(name[5:]))
    return traffic.suite(name)


def check_map(name, manifest, header):
    if name.startswith("banks"):
        entries = [(f"BANK{i}", 0x1000 + i*16, 16) for i in range(int(name[5:]))]
        masters, policy = 2, "rr"
    else:
        masters, windows, policy = traffic.CASES["dual" if name == "cpu" else name]
        if name == "cpu" and windows != cpu.WINDOWS:
            raise ValueError("inconsistent CPU memory map")
        names = ["IO"] if name == "single" else ["ROM", "RAM", "IO"]
        entries = [(key, *w) for key, w in zip(names, windows, strict=True)]
    windows = [dict(name=key, base=addr, size=size) for key, addr, size in entries]
    if (manifest["windows"] != windows or manifest["masters"] != masters
            or manifest["policy"] != policy or (manifest["clock"], manifest["reset"]) != ("clk", "rst")):
        raise ValueError(f"{name}: incorrect project map")
    macros = {}
    for key, addr, size in entries:
        macros[f"XUMI_{key}_BASE"] = addr
        macros[f"XUMI_{key}_SIZE"] = size
    lines = header.splitlines()
    if lines[:2] != ["#ifndef XUMI_MAP_H", "#define XUMI_MAP_H"] or lines[-1] != "#endif":
        raise ValueError(f"{name}: broken include guard")
    for line in lines[2:-1]:
        define, key, value = line.split()
        if define != "#define" or not value.endswith("u") or macros.pop(key, None) != int(value[:-1], 0):
            raise ValueError(f"{name}: wrong firmware definition {line}")
    if macros:
        raise ValueError(f"{name}: missing firmware definitions {macros}")


def prepare(work, name):
    top = materialize(work, name)
    manifest = json.loads((work / "project.json").read_text())
    check_map(name, manifest, (work / "addresses.h").read_text())
    args = [top + ".xdl"]
    for lib in manifest["libraries"]:
        args.extend(["--lib", lib + ".xdl"])
    files = {p.name: sha256(p.read_bytes()).hexdigest() for p in work.glob("*.xdl")}
    if (manifest["top"] != top or manifest["version"] != 1
            or sorted(files) != sorted(a for a in args if a != "--lib")):
        raise ValueError(f"{name}: inconsistent project files")
    return args, files


def check(work: Path, name, binaries, quick=False):
    args, files = prepare(work, name)
    ports, graph, links = design(name)
    command = [binaries["interpreter"], *args]
    mapping = json.loads(success(invoke(work, command, "--emit", "map")))
    if files != mapping["sources"] or ports.name != mapping["top"]:
        raise ValueError(f"{name}: stale source mapping or wrong top")
    check_hierarchy(mapping["definitions"], graph)
    rows, counts = vectors(name)
    if quick:
        # Stop after the first completed response, including both handshakes.
        end = next(n for n, (pins, _, pre) in enumerate(rows, 1)
                   if not pins["rst"] and any(pre[f"m{i}_{ch}valid"] and
                   (pre | pins)[f"m{i}_{ch}ready"] for i in range(1 if name == "single" else 2)
                   for ch in ("b", "r")))
        rows = rows[:end]
    payload = vectors_text(SimpleNamespace(vectors=rows))
    (work / "vectors.jsonl").write_text(payload)
    report = dict(samples=len(rows), files=files, bindings=binding_check(name, mapping),
                  children=len(mapping["paths"])-1, vectors_sha256=sha256(payload.encode()).hexdigest(),
                  engines=[], manifest_sha256=sha256((work / "project.json").read_bytes()).hexdigest())
    for engine, binary in binaries.items():
        actual = simulation(work, [binary, *args], engine, rows)
        if not quick and name in traffic.CASES and traffic.audit(name, actual) != counts:
            raise ValueError(f"{name} {engine}: incorrect competition trace")
        if not quick and name == "cpu" and cpu.audit(actual) != counts:
            raise ValueError(f"{name} {engine}: incorrect CPU or target trace")
        report["engines"].append(engine)
    if not quick:
        report["events"] = counts
        report["rtl"] = {target: replay_rtl(work, command, target, ports, rows, mapping,
                                            graph, links) for target in ("sv", "v")}
    return report
