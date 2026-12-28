"""The single slot, two independent applications, preserved Batch and both first drafts."""

from dataclasses import replace
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ..baselines.runner import FORMATS, hardware
from ..round3.batches import adapt
from ..round4 import HERE as ROUND4, material, vectors
from ..rtl_map.audit import require, token
from ..stage6a.oracle import vectors_text
from ..stage7a.runner import check_hierarchy, invoke, success
from ..stage7d.measure import digest
from ..stage13.cases import Case, LIB, SITES, buffer, example
from ..stage13.hardware import logic
from ..stage13.replay import simulate
from ..stage17 import original, migrate
from ..stage22.project import definition
from . import HERE, STD, fingerprint

SOURCE = LIB / "trial/XStored.xdl"
SLOT = (HERE / "Slot.xdl").read_text()
ANSWERS = ROUND4 / "answers"
WIDTHS = (1, 7, 8, 16)


def check_identity(old):
    """Check the original Stored source before borrowing historical trials."""
    require(SOURCE.read_text().split("\n", 1)[1] == old.replace("module Stored[", "module XStored["),
            "Stored implementation changed, repeat holdout and independent editing")


def install(work):
    for path in (LIB / "trial.xdl", *(LIB / "trial").glob("*.xdl"), STD / "flow.xdl", STD / "XCutReady.xdl"):
        dest = work / path.relative_to(LIB)
        dest.parent.mkdir(exist_ok=True)
        shutil.copyfile(path, dest)


def group(name, instances):
    return {name: instances, **{child: {} for child in instances.values()}}


def slot(width):
    return definition("flow", "XStored", W=width)


def run_case(work, programs, case, graph, args, fault=None):
    """Check old and candidate interpreters, explicit ORC, candidate RTL and both RTLIL levels."""
    cmd = [programs["compiler"], case.name + ".xdl", *args]
    for name, value in case.params.items():
        cmd += ["-P", f"{name}={value}"]
    stimulus = vectors_text(case)
    (work / "vectors.jsonl").write_text(stimulus)
    for name, exe in programs.items():
        mode = "orc" if name == "orc" else "interpreter"
        actual = simulate(work, [exe, *cmd[1:]], mode, case, fault)
        require(actual == ("detected" if fault else "passed"), f"{name} {actual}")
    info = json.loads(success(invoke(work, cmd, "--emit", "netmap")))
    defs = info["definitions"]
    check_hierarchy(defs, graph)
    top = defs[case.name]
    for site, kind in graph[case.name].items():
        if not kind.startswith("std$flow$$"):
            continue
        ref = defs[kind]
        call = top["instances"][site]
        require(ref["source"] == "trial/XStored.xdl" and ref["parameters"] == {"W": int(kind.split("$")[-1])}
                and info["sources"][ref["source"]] == digest(SOURCE), "wrong binding")
        require(token(SOURCE.read_bytes().splitlines(), ref["at"]) == b"XStored", "wrong declaration")
        require(token((work / cmd[1]).read_bytes().splitlines(), call["source"]).decode() == site,
                "wrong call site")
        require(info["paths"][f"{case.name}.{site}"] == kind, "wrong specialization")
    costs = {}
    for fmt in FORMATS:
        text = success(invoke(work, cmd, "--emit", fmt))
        hardware(work, SimpleNamespace(GRAPH=graph), case, fmt, text, fault, case.state_bits)
        mapped = json.loads((work / "mapped.json").read_bytes())["modules"][case.name]
        costs[fmt] = logic(mapped)
        if not fault:
            require(costs[fmt]["flops"] == case.state_bits, f"{case.name} changed state")
    return dict(samples=len(case.vectors), vectors=fingerprint(stimulus),
                sources=fingerprint(info["sources"]), costs=costs, fault=list(fault) if fault else None)


GROUP = ["--library", "std.flow=std/flow.xdl"]


def cold(work, exe, width):
    rows = [dict(inputs=dict(clk=clk, rst=1, valid_in=0, data_in=0, ready_out=0)) for clk in (0, 1)]
    (work / "cold.jsonl").write_text("".join(json.dumps(r)+"\n" for r in rows))
    cmd = [exe, "Slot.xdl", *GROUP, "-P", f"W={width}"]
    lines = success(invoke(work, cmd, "--events", "cold.jsonl", "--known-bits")).splitlines()
    first, second, done = map(json.loads, lines)
    require(done == dict(checked=0, engine="interpreter", events=2, status="ok"), "cold completion")
    require(first["after"] == {pin: dict(value=0, known=0) for pin in ("valid_out", "ready_in", "data_out")},
            "unknown state before reset")
    require(second["after"] == dict(data_out=dict(value=0, known=(1 << width)-1),
                                    valid_out=dict(value=0, known=1), ready_in=dict(value=1, known=1)),
            "not clear after first reset")


def refuse(work, cmd, code):
    result = invoke(work, cmd, "--emit", "signature")
    require(result.returncode == 1 and not result.stdout and code + ":" in result.stderr,
            f"expected {code}, got {result.stderr}")


def traffic(rows):
    accepted = delivered = cancelled = stalls = replaced = 0
    for pins, after, before in rows:
        if pins["rst"]:
            cancelled += before["valid_out"]
            continue
        offer = pins["valid_in"] and before["ready_in"]
        take = pins["ready_out"] and before["valid_out"]
        accepted += offer
        delivered += take
        replaced += offer and take
        stalls += not pins["ready_out"] and before["valid_out"]
    require(min(replaced, stalls, cancelled) > 0 and accepted == delivered + cancelled
            and not after["valid_out"], "missing stall, replacement, cancel or drain")
    return dict(accepted=accepted, delivered=delivered, replaced=replaced, cancelled=cancelled, stalls=stalls)


def minimum(work, programs):
    file = work / "Slot.xdl"
    file.write_text(SLOT)
    coverage = {}
    runs = {}
    for w in range(1, 17):
        case = replace(buffer(w), name="Slot")
        graph = group("Slot", {"queue": slot(w)})
        coverage[str(w)] = traffic(case.vectors)
        runs[str(w)] = run_case(work, programs, case, graph, GROUP)
        require(all(c["ready_depth"] for c in runs[str(w)]["costs"].values()), "missing reverse path")
        for name in ("baseline", "compiler"):
            cold(work, programs[name], w)
    cmd = [programs["compiler"], "Slot.xdl", *GROUP]
    refuse(work, [*cmd, "-P", "W=0"], "E_PARAM")
    refused = "import old.trial as Old\n" + SLOT
    file.write_text(refused)
    refuse(work, [*cmd, "--library", "old.trial=trial.xdl"], "E_LIBRARY")
    file.write_text(SLOT.replace("import std.flow", "import old.trial as Old").replace("flow.", "Old."))
    case = replace(buffer(8), name="Slot")
    original_graph = group("Slot", {"queue": "old$trial$$XStored$W$8"})
    legacy = run_case(work, programs, case, original_graph, ["--library", "old.trial=trial.xdl"])
    require(legacy["costs"] == runs["8"]["costs"], "different legacy costs")
    file.write_text(SLOT)
    graph = group("Slot", {"queue": slot(8)})
    require(run_case(work, programs, case, graph, GROUP) == runs["8"], "restore failed")
    return dict(widths=runs, coverage=coverage, legacy=legacy, refused=["E_PARAM", "E_LIBRARY"])


def numeric(work, programs):
    """Exhaust all signed ten-bit inputs, inject stalls and bubbles, drain."""
    samples = []
    pending = None

    def view(ready):
        active = pending is not None
        value = pending if active else 0
        return dict(ready_in=int(not active or ready), valid_out=int(active),
                    data_out=max(-128, min(127, value)) & 1023, clipped=int(not -128 <= value <= 127))

    def cycle(word=None, ready=1, reset=0):
        nonlocal pending
        pins = dict(valid_in=int(word is not None), data_in=(word or 0) & 1023, ready_out=ready, rst=reset)
        before = view(ready)
        if reset or ready:
            pending = None
        if not reset and before["ready_in"]:
            pending = word
        samples.append((pins, view(ready), before))

    cycle(reset=1)
    for value in range(-512, 512):
        if value % 7 == 0 and pending is not None:
            cycle(value, ready=0)
        cycle(value)
        if value % 19 == 0:
            cycle()
    cycle()
    case = replace(example(), vectors=samples)
    lib = ["--lib", "trial/XNarrow.xdl", "--lib", "trial/XExtend.xdl"]
    original_graph = {k: v for k, v in SITES.items() if k != "slot"}
    path = work / "LimitStage.xdl"
    path.write_text((HERE / path.name).read_text())
    base = run_case(work, programs, case, group(case.name, original_graph), lib)
    text = (LIB / "examples" / path.name).read_text()
    path.write_text("import std.flow\n" + text.replace(" = XStored[", " = flow.XStored["))
    migrated = run_case(work, programs, case, group(case.name, dict(original_graph, slot=slot(9))), lib + GROUP)
    return dict(explicit=base, grouped=migrated)


def fabric(work, programs):
    project = original(work, "Fabric")
    # The RTL bench packs every row at full width. Like the simulator, it
    # skips checking the pre-edge state on the first synchronous reset.
    pins, after, before = project.rows[0]
    require(before is None and pins["rst"] == 1, "first reset contract changed")
    project.rows[0] = pins, after, after
    case = Case("Fabric", {}, dict(clk=1, **project.inputs), project.outputs, project.rows, 80)
    lib = ["--lib", "Merge.xdl"]
    base = run_case(work, programs, case, project.graph, lib + ["--lib", "Slot.xdl"])
    migrate.replace("Fabric", work, project)
    path = work / "Fabric.xdl"
    path.write_text("import std.flow\n" + path.read_text().replace(" = XStored[", " = flow.XStored["))
    graph = group("Fabric", {k: ("Merge" if v == "Merge" else slot(12))
                             for k, v in project.graph["Fabric"].items()})
    migrated = run_case(work, programs, case, graph, lib + GROUP)
    _, old, new, fault = project.faults["stale"]
    path.write_text(path.read_text().replace(old, new))
    failed = run_case(work, programs, case, graph, lib + GROUP, fault)
    return dict(explicit=base, grouped=migrated, unmasked=failed)


def holdout(work, programs):
    rows, coverage = adapt.suite()
    spec = adapt.version(work, "stored")
    check_identity(spec.SOURCES[-1].read_text())
    case = Case("Batch", {}, dict(clk=1, **spec.INPUTS), spec.OUTPUTS, rows, 54)
    path = spec.SOURCES[0]
    old = run_case(work, programs, case, spec.GRAPH, ["--lib", "Stored.xdl"])
    path.write_text("import std.flow\n" + path.read_text().replace(" = Stored[", " = flow.XStored["))
    new = run_case(work, programs, case, group("Batch", {"entry": slot(21)}), GROUP)
    require(old["costs"] == new["costs"], "Batch cost changed")
    return dict(original=old, grouped=new, coverage=coverage)


def drafts(work, programs):
    prior = material("queue-lib")["Stored.xdl"]
    check_identity(prior)
    (work / "Stored.xdl").write_text(prior)
    result = {}
    for width in WIDTHS:
        rows = [(r["inputs"], r["expect"], r.get("before", r["expect"])) for r in vectors("queue-lib", width)]
        case = replace(buffer(width), name="Chain", vectors=rows, state_bits=4*(width+1))
        path = work / "Chain.xdl"
        path.write_text((ANSWERS / "queue-old" / path.name).read_text())
        base = run_case(work, programs, case, {"Chain": {}}, [])
        answer = (ANSWERS / "queue-lib" / path.name).read_text()
        path.write_text(answer)
        graph = group("Chain", dict.fromkeys(("s0", "s1", "s2", "s3"), f"Stored$W${width}"))
        old = run_case(work, programs, case, graph, ["--lib", "Stored.xdl"])
        path.write_text("import std.flow\n" + answer.replace(" = Stored[", " = flow.XStored["))
        grouped = group("Chain", dict.fromkeys(graph["Chain"], slot(width)))
        new = run_case(work, programs, case, grouped, GROUP)
        require(old["costs"] == new["costs"], "Chain cost changed")
        result[str(width)] = dict(explicit=base, original=old, grouped=new)
    return result


def check(which, programs):
    with TemporaryDirectory(prefix="xdl-75-") as temp:
        work = Path(temp)
        install(work)
        return which(work, programs)
