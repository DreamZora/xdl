"""Trace checking is postprocessing. Only the unchanged baseline and its archived
faults are compiled. Supply stimuli, never expected answers, to the interpreter."""
from pathlib import Path
from time import perf_counter_ns
import re
from tempfile import TemporaryDirectory

from ...round1.monitor.__main__ import replay, location
from ...round1.monitor.properties import Difference
from ...stage5.runner import edit
from ...stage7d.measure import digest
from ...stage8b.simulation.trace import validate
from .check import named, pins


def trace(work, command, rows, widths):
    samples = replay(work, command, rows, "interpreter")
    for _, after, before in samples:
        for fields in (after, before):
            if fields is not None:
                validate(fields, widths, False)
                if None in fields.values():
                    raise ValueError("unknown pin in two-state sample")
    return samples


def failure(fn, *args):
    try:
        fn(*args)
    except Difference as diff:
        return dict(key=list(diff.key), rule=diff.rule)
    return None


def sources(work):
    return {p.name: digest(p) for p in sorted(work.glob("*.xdl"))}


def faults(task, work, command):
    rows = task.fault_rows or task.rows
    results = {}
    for key, (name, old, new, expected) in task.mutations.items():
        path = work / name
        text = path.read_text()
        injection = location(path, re.escape(old))
        path.write_text(edit(text, old, new))
        try:
            actual = trace(work, command, rows, task.widths)
        finally:
            path.write_text(text)
        full = failure(pins, actual, rows)
        if not full or tuple(full["key"][:len(expected)]) != expected:
            raise ValueError(f"{key} full pins: expected {expected}, got {full}")
        event = failure(named, task.binding, actual, rows)
        # The first invalid payload is deliberately unobserved. Only an active
        # frame boundary can expose the bypass. Tail pollution is masked by B.
        target = full["key"]
        if key == "flag_bypass":
            target = [13 if task.name == "rle1" else 4, "after", "last_out", 1, 0]
        elif key == "tail_k":
            target = None
        if (event and event["key"]) != target:
            raise ValueError(f"{task.name}.{key} named: expected {target}, got {event}")
        for hit in (full, event):
            if hit:
                pin = hit["key"][2]
                hit["driver"] = location(work / command[1], rf"\bdrive +{pin}\b")
        results[key] = dict(injection=injection, pins=full, named=event)
    return results


def measure(task, actual, rounds):
    samples = []
    for i in range(rounds):
        pair = {}
        for label in (("pins", "named") if i % 2 == 0 else ("named", "pins")):
            start = perf_counter_ns()
            if label == "pins":
                pins(actual, task.rows)
            else:
                named(task.binding, actual, task.rows)
            pair[label] = perf_counter_ns() - start
        samples.append([pair["pins"], pair["named"]])
    return samples


def run(task, binary, quick, rounds):
    with TemporaryDirectory(prefix="xumi-monitor-") as tmp:
        work = Path(tmp)
        command = task.build(work, binary)
        snapshot = sources(work)
        actual = trace(work, command, task.rows, task.widths)
        pins(actual, task.rows)
        metrics = named(task.binding, actual, task.rows)
        latency = measure(task, actual, rounds)
        if sources(work) != snapshot:
            raise ValueError("monitor changed Xumi sources")
        data = dict(edges=len(actual), sources=snapshot, inputs=digest(work / "vectors.jsonl"),
                    observed=metrics)
        if not quick:
            data["faults"] = faults(task, work, command)
            if data["faults"]:
                data["fault_edges"] = len(task.fault_rows or task.rows)
                data["fault_inputs"] = digest(work / "vectors.jsonl")
        if sources(work) != snapshot:
            raise ValueError("mutation was not rolled back")
        return data, latency
