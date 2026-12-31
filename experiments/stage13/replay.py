"""Exercise the delivered files, including the example, in fresh directories."""

from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from . import library
from ..baselines.runner import check_fault, project
from ..stage5.runner import edit
from ..stage6a.oracle import _check, _samples, vectors_text
from ..stage6b import runner as events
from ..stage7a.runner import check_hierarchy, invoke, success
from ..stage7d.measure import digest
from .cases import FAULTS, SITES, cases, event_case
from .hardware import FORMATS, replay


def plans():
    tested = set()
    for case in cases():
        yield case, False
        if case.name in FAULTS and case.name not in tested:
            tested.add(case.name)
            yield case, True
    if tested != set(FAULTS):
        raise ValueError("missing fault cases")


def prepare(work, binary, case, mutated=False, *, historical=False):
    files = [library(path, historical) for path in case.sources]
    command = project(work, binary, SimpleNamespace(SOURCES=files))
    for key, value in case.params.items():
        command.extend(("-P", f"{key}={value}"))
    fault = None
    if mutated:
        src, replacement, fault = FAULTS[case.name]
        if case.name == "XMaskMerge" and not historical:
            # The mask on the new data path now controls merged independently of changed.
            src, replacement = "(replacement & mask)", "replacement"
        path = work / command[1]
        path.write_text(edit(path.read_text(), src, replacement))
        n, phase, signal, expected, actual = fault
        if expected == actual or case.vectors[n-1][2 if phase == "before" else 1][signal] != expected:
            raise ValueError(f"inconsistent mutation {fault}")
    text = (events.vectors(event_case(case), True) if case.name == "XLevelSync"
            else vectors_text(case))
    (work / "vectors.jsonl").write_text(text)
    return command, fault


def simulate(work, command, engine, case, fault):
    explicit = case.name == "XLevelSync"
    mode = "--events" if explicit else "--sim"
    proc = invoke(work, command, mode, "vectors.jsonl", "--engine", engine, "--batch-size", "7")
    reason = {"XLevelSync": "explicit clock events", "XFifo": "memory cells"}.get(case.name)
    if max(case.outputs.values()) > 128:
        reason = "up to 128 bits, got 129 bits"
    if engine == "orc" and reason:
        if proc.returncode != 1 or proc.stdout or "E_TARGET:" not in proc.stderr or reason not in proc.stderr:
            raise ValueError(f"expected controlled ORC refusal for {reason}, got {proc.stderr}")
        return "E_TARGET"
    if fault:
        if not explicit:
            check_fault(proc, command, case, fault)
        else:
            n, _, signal, expected, actual = fault
            detail = f"event {n} signal={signal} expected={expected} actual={actual} inputs="
            match = re.match(r"XLevelSync\.xdl:\d+:\d+: E_MISMATCH: " + re.escape(detail), proc.stderr)
            if not match or proc.returncode != 1 or len(proc.stdout.splitlines()) != n-1:
                raise ValueError(f"expected {detail}, got {proc.stderr}")
            inputs, _ = json.JSONDecoder().raw_decode(proc.stderr[match.end():])
            _check(json.dumps(inputs), case.vectors[n-1][0], "event inputs")
            for i, line in enumerate(proc.stdout.splitlines(), 1):
                _check(line, dict(event=i, after=case.vectors[i-1][1]), f"event {i}")
        return "detected"
    if explicit:
        events.verify_sim(event_case(case), proc, True, False)
    else:
        lines = success(proc).splitlines()
        n = len(case.vectors)
        if len(lines) != n + 1:
            raise ValueError(f"{engine} incomplete replay")
        _samples(case, lines[:-1])
        _check(lines[-1], dict(samples=n, checked=n, engine=engine, status="ok"), "completion")
    return "passed"


def mapped_outputs(work, command, case):
    mapping = json.loads(success(invoke(work, command, "--emit", "netmap")))
    check_hierarchy(mapping["definitions"], case.graph)
    sources = {p.name: digest(work / p.name) for p in case.sources}
    paths = {case.name: case.name}
    if case.name == "LimitStage":
        paths.update({"LimitStage." + site: name for site, name in SITES.items()})
    if mapping["sources"] != sources or mapping["paths"] != paths:
        raise ValueError("source, path or specialization drift")
    for name, body in mapping["definitions"].items():
        module, *parts = name.split("$")
        params = {k: int(v) for k, v in zip(parts[::2], parts[1::2], strict=True)}
        if body["parameters"] != (params or case.params) or body["source"] != module + ".xdl":
            raise ValueError(f"wrong specialization {name}")
        lines = (work / body["source"]).read_text().splitlines()
        if not lines[body["at"]["line"]-1].startswith("module " + module):
            raise ValueError(f"missing module source {module}")
        for site, child in body.get("instances", {}).items():
            if f"inst {site} = " not in lines[child["source"]["line"]-1]:
                raise ValueError(f"missing call site {site}")
    return mapping["outputs"]


def trial(binary, orc, quick, case, mutated, *, historical=False):
    with TemporaryDirectory(prefix="xumi-trial-") as tmp:
        work = Path(tmp)
        command, fault = prepare(work, binary, case, mutated, historical=historical)
        result = dict(rows=len(case.vectors), vectors=digest(work / "vectors.jsonl"),
                      source=digest(work / command[1]), first_difference=fault,
                      interpreter=simulate(work, command, "interpreter", case, fault),
                      orc="not_run", hardware={})
        if orc:
            result["orc"] = simulate(work, [orc, *command[1:]], "orc", case, fault)
        if not quick:
            outputs = mapped_outputs(work, command, case)
            for target in FORMATS:
                text = success(invoke(work, command, "--emit", target))
                if outputs[target]["sha256"] != sha256(text.encode()).hexdigest():
                    raise ValueError(f"{target} output does not match netmap")
                result["hardware"][target] = replay(work, case, target, text, fault)
        return result
