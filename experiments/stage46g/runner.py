"""Bind ordinary library files, verify real paths and replay all observable pins."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.legacy_release import source as v1_source
from ..axi_lite.protocol import structural_ports
from ..axi_lite.replay import simulation, wiring
from ..baselines.runner import FORMATS, check_fault
from ..interconnect.replay import binding_check
from ..rtl_map.audit import require
from ..stage5.runner import edit
from ..stage6a.oracle import vectors_text
from ..stage7a.runner import check_hierarchy, invoke, success
from ..stage7d.measure import digest
from ..stage22.project import refusal
from ..stage46a.hardware import measure
from ..stage46a.projects import BIND, FILES, STD

FAULTS = {
    ("EdgeMask", "fault-limit"): ("all", "EdgeMask", "let level = limits.data_out",
                                   "let level = threshold", (89, "after", "mask_out", 3, 2)),
    ("EdgeMask", "fault-mask"): ("all", "EdgeMask", "ready_b = ready_mask",
                                  "ready_b = ready_gray", (45, "after", "valid_mask", 0, 1)),
    ("AxiBridge", "fault-fork"): ("fork", "AxiBridge", "ready_b = wready", "ready_b = awready",
                  (3, "after", "wvalid", 1, 0)),
    ("AxiDevice", "fault-skid"): ("skid", "AxiDevice", "ready_out = address.valid_out", "ready_out = awvalid",
                  (68, "after", "wready", 1, 0)),
    ("AxiDevice", "fault-delay"): ("delay", "AxiDevice", "advance = !pending_b | bready", "advance = 1",
                (4, "after", "awready", 0, 1)),
    ("Fabric", "fault-join"): ("join", "AxiInbox", "cat(awprot, awaddr)", "cat(awprot ^ 1, awaddr)",
               (6, "after", "s2_awprot", 1, 0)),
}


def materialize(work, suite, top, variant):
    fault = None
    if (top, variant) in FAULTS:
        variant, file, old, new, fault = FAULTS[top, variant]
    case, args, graph, links, stats = suite.project(work, top, variant)
    if variant != "base":
        (work / STD).mkdir(parents=True)
        for p in FILES:
            (work / p).write_bytes(v1_source(p).read_bytes())
        args += BIND
    if fault:
        path = work / (file+".xdl")
        path.write_text(edit(path.read_text(), old, new))
    return case, args, graph, links, stats, fault


def check_project(work, cmd, case, graph):
    text = success(invoke(work, cmd, "--emit", "netmap"))
    (work / "map.json").write_text(text)
    mapping = json.loads(text)
    check_hierarchy(mapping["definitions"], graph)
    sources = {str(p.relative_to(work)): digest(p) for p in work.rglob("*.xdl")}
    require(mapping["sources"] == sources, "source inventory")
    paths = {case.name: case.name}
    todo = list(paths)
    while todo:
        path = todo.pop()
        for site, child in graph[paths[path]].items():
            name = path+"."+site
            paths[name] = child
            todo.append(name)
            if child.startswith("std$queues$$"):
                local, *p = child.split("$$")[1].split("$")
                entry = mapping["definitions"][child]
                require(entry["source"] == str(STD / (local+".xdl")), name)
                require(entry["parameters"] == dict(zip(p[::2], map(int, p[1::2]), strict=True)), name)
    require(mapping["paths"] == paths, "specialized paths")
    if case.name == "AxiLoop":
        wiring(mapping)
    if case.name == "Fabric":
        binding_check("dual", mapping)
    return dict(project=sha256(json.dumps(sources, sort_keys=True).encode()).hexdigest(),
                instances={p: mod for p, mod in paths.items() if mod.startswith("std$")})


def hardware(work, cmd, case, graph, links, fault):
    verify = ["--verify-map", "map.json"]
    costs = {}
    for target in FORMATS:
        text = success(invoke(work, cmd, "--emit", target))
        path = "emitted."+target
        (work / path).write_text(text)
        verify.extend(["--verify-"+target, path])
        costs[target] = measure(work, case, graph, target, text, fault)
        if links and not fault:
            mapped = json.loads((work / "mapped.json").read_text())["modules"][case.name]
            result = structural_ports(mapped, links)
            require(result["registers"] == costs[target]["flops"], "clocked state")
            costs[target]["paths"] = result["paths"]
    success(invoke(work, cmd, *verify))
    return costs


def run(suite, top, variant, binary, orc, quick):
    with TemporaryDirectory(prefix="xdl-queue-uses-") as tmp:
        work = Path(tmp)
        case, args, graph, links, stats, fault = materialize(work, suite, top, variant)
        cmd = [binary, *args]
        result = check_project(work, cmd, case, graph)
        file = work / "vectors.jsonl"
        file.write_text(vectors_text(case))
        result.update(vectors=digest(file), edges=len(case.vectors))
        for engine, path in (("interpreter", binary), ("orc", orc)):
            if not path:
                continue
            exe = [path, *args]
            if engine == "orc" and "VideoEdge" in graph:
                refusal(work, [*exe, "--sim", file.name, "--engine", "orc"],
                        "E_TARGET", "LLVM ORC does not support memory recent")
                result[engine] = "memory_rejected"
            elif fault:
                proc = invoke(work, exe, "--sim", file.name, "--engine", engine)
                check_fault(proc, exe, case, fault)
                result[engine] = list(fault)
            else:
                simulation(work, exe, engine, case.vectors)
                result[engine] = "passed"
        if not quick:
            result["hardware"] = hardware(work, cmd, case, graph, links, fault)
        return result, stats
