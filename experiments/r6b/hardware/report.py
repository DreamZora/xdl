"""Relate program work and synthesized hardware to the matching R5 topology."""
from functools import cache
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...r5 import native
from ...r5.__main__ import summary
from ...r5.hardware import BUSES, PROFILES, SIZE, TARGETS, prepare as previous
from ...r5.hardware.report import (ARCHIVE as R5, CASES, check_response, check_return_delta,
                                  costs, inputs as old_inputs)
from ...r5.paired import RESULTS, MODES
from ...r5.system import audit as old_audit
from ...stage7d.measure import digest
from ...stage8b.system_hw.report import emit, validate
from .fetches import metrics

ARCHIVE = Path(__file__).with_name("results.json")


@cache
def baseline():
    return json.loads(R5.read_bytes())


@cache
def original(bus, profile):
    """Recompute physical ROM activity from the original R5 stimulus."""
    with TemporaryDirectory() as temp:
        work = Path(temp)
        case = previous(work, bus, profile)
        if old_inputs(work, bus, case) != baseline()["inputs"][f"{bus}/{profile}"]:
            raise ValueError("R5 stimulus changed")
        trace = native(case.rows, case.samples) if bus == "axi" else old_audit(case, case.rows)[0]
        old = summary(trace)
        mode = dict(zip(BUSES, MODES, strict=True))[bus]
        if old != json.loads(RESULTS.read_bytes())["projects"][profile][mode]["events"]:
            raise ValueError("R5 ordered events changed")
        graph = {name: dict(children) for name, children in case.graph.items()}
        graph["PipeCore32"] = graph.pop("IrqCore32")
        wrapper = "CoreAxi" if bus == "axi" else "CoreAhb"
        graph[wrapper]["cpu"] = "PipeCore32"
        return (metrics(case.rows[:case.samples], trace), old, graph,
                case.ports.inputs, case.ports.outputs)


def inputs(work, bus, case):
    from ..system import audit
    trace, checks = audit(case, case.rows)
    old, previous_events, graph, ins, outs = original(bus, case.profile)
    if case.graph != graph or case.ports.inputs != ins or case.ports.outputs != outs:
        raise ValueError("the core swap changed MCU hierarchy or ports")
    if len(case.rows) != case.samples + SIZE // 4:
        raise ValueError("incomplete memory scan")
    observed = summary(trace)
    for field in ("rom_sha256", "ram_sha256", "tx"):
        if observed[field] != previous_events[field]:
            raise ValueError(f"changed {field}")
    body = case.rows[:case.samples]
    now = metrics(body, trace, overlap=checks["overlap"], discarded=checks["discarded"])
    pending = [v["prdata"] for _, _, v in body[1:]
               if v["psel"] and v["penable"] and v["pready"] and not v["pwrite"]
               and v["paddr"] == 0x1074]
    return dict(before=old, after=now, pending=pending, scan=SIZE//4,
                same_events=observed == previous_events, events=observed,
                vectors_sha256=digest(work/"vectors.jsonl"))


def delta(old, new):
    return {field: new[group][field] - old[group][field]
            for group, field in (("mapped", "cells"), ("mapped", "flops"),
                                 ("logic", "combinational"), ("logic", "depth"))}


def check_record(bus, case, target, record):
    validate(case, target, record)
    costs(record)
    if bus != "axi":
        check_response(bus, record["logic"].get("response"))
    old = baseline()["projects"][f"{bus}/{case.profile}"][target]
    if record["raw"] != old["raw"] or record["sha256"] == old["sha256"]:
        raise ValueError(f"{target}: changed board bindings or stale core")
    stage = record["logic"]["cpu"]
    if (not 1 <= stage["phase"] <= 7 or not 0 <= stage["offered_pc"] <= 32 or
            stage["arbitrate"] != 1 or stage["killed"] != 1):
        raise ValueError(f"{target}: unexpected pipeline state {stage}")
    if record["delta"] != delta(old, record):
        raise ValueError(f"{target}: incorrect cost delta")


def review(report, compiler=None):
    if set(report["projects"]) != set(CASES) or set(report["inputs"]) != set(CASES):
        raise ValueError("expected all six firmware and fabric pairs")
    if report["r5_sha256"] != digest(R5):
        raise ValueError("baseline archive changed")
    from ..system import prepare
    counts = dict.fromkeys(BUSES, 0)
    for name, results in report["projects"].items():
        if set(results) != set(TARGETS):
            raise ValueError(f"{name}: expected four hardware targets")
        bus, profile = name.split("/")
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            case = prepare(work, bus, profile)
            if inputs(work, bus, case) != report["inputs"][name]:
                raise ValueError(f"{name}: changed stimulus, event ordering or physical fetch counts")
            for target, result in results.items():
                check_record(bus, case, target, result)
                if compiler:
                    _, output = emit(work, compiler, case, target)
                    if any(result[k] != output[k] for k in ("sha256", "bytes")):
                        raise ValueError(f"{name} {target}: changed export")
            counts[bus] += case.samples
    check_return_delta(report["projects"])
    exports = len(CASES) * len(TARGETS)
    return dict(exports=exports, replays=2*exports, samples=counts,
                firmware_cycles=2*len(TARGETS)*sum(counts.values()),
                scan_cycles=2*exports*(SIZE//4))
