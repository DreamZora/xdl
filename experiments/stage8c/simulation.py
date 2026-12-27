"""Exercise the actual CLI. Compile each edited project in an isolated directory."""
import json
import re

from ..stage5.runner import edit
from ..stage6a.oracle import _check
from ..stage7a.runner import invoke, success
from ..stage7d.measure import digest
from . import Design, FORMATS

EVENT = Design("EventBridge", 1, 1)
FIFO = Design("AsyncFifo", 8, 4)
TWINS = Design("Twins")
RELAY = Design("Relay", 8, 4)

# Source substitutions are tied to one file and must each apply exactly once.
# Freeze the first observable difference, including its values, for all paths.
FAULTS = {
    "skip_hold": (EVENT, "event.xdl", "accept link(ready_out)", "accept link(1)",
                  (88, "valid_out", 1, 0)),
    "bad_bit": (FIFO, "async_fifo.xdl", "valid_in, data_in", "valid_in, data_in ^ 1",
                (62, "data_out", 186, 187)),
    "frozen_parent": (TWINS, "Twins.xdl", "next prev_word = source.value", "next prev_word = prev_word",
                      (15, "prior", 1, 0)),
    "delayed_sum": (RELAY, "Consumer.xdl", "sum +% value", "sum +% last_word",
                    (65, "total", 1, 0)),
}

INVALID = {
    "same_clock": (EVENT, "event.xdl", "E_CHANNEL", ("falling(clk_dst)", "falling(clk_src)")),
    "same_domain": (EVENT, "event.xdl", "E_CHANNEL", ("to dst", "to src")),
    "missing_send": (EVENT, "event.xdl", "E_CHANNEL", ("send link(valid_in)", "")),
    "split_reset": (EVENT, "event.xdl", "E_CHANNEL",
                    ("in rst_n: reset", "in rst_n: reset, in other: reset"),
                    ("falling(clk_dst) reset async_sync low(rst_n)", "falling(clk_dst) reset async_sync low(other)")),
    "reset_mode": (EVENT, "event.xdl", "E_RESET",
                   ("falling(clk_dst) reset async_sync", "falling(clk_dst) reset sync")),
    "wrong_owner": (EVENT, "event.xdl", "E_CDC", ("link.ready", "link.valid")),
    "wrong_accept": (EVENT, "event.xdl", "E_CDC", ("accept link(ready_out)", "accept link(valid_in)")),
    "bypass": (FIFO, "async_fifo.xdl", "E_CDC", ("link.data", "data_in")),
    "payload": (FIFO, "async_fifo.xdl", "E_TYPE", ("valid_in, data_in", "valid_in, valid_in")),
    "too_shallow": (FIFO, "async_fifo.xdl", "E_CHANNEL", ("W, D", "W, 1")),
    "non_power": (FIFO, "async_fifo.xdl", "E_CHANNEL", ("W, D", "W, 3")),
    "child_clock": (TWINS, "Twins.xdl", "E_CLOCK", ("c = clk_src", "c = clk_dst")),
    "child_reset": (TWINS, "Producer.xdl", "E_RESET", ("low(clear_n)", "high(clear_n)")),
    "reserved": (TWINS, "Producer.xdl", "E_NAME", ("reg ordinal", "reg send")),
    "fifo_clock": (RELAY, "Relay.xdl", "E_CLOCK", ("clk_dst = clk_dst", "clk_dst = clk_src")),
    "fifo_input": (RELAY, "Relay.xdl", "E_CDC", ("data_in = source.value", "data_in = sink.total")),
    "fifo_ready": (RELAY, "Relay.xdl", "E_CDC", ("ready_out = sink.take", "ready_out = source.offer")),
}


def project(work, compiler, design, filename=None, *edits):
    command = [compiler]
    for i, path in enumerate(design.sources):
        text = path.read_text()
        if path.name == filename:
            for before, after in edits:
                text = edit(text, before, after)
        (work / path.name).write_text(text)
        if i:
            command.append("--lib")
        command.append(path.name)
    if filename and not any(s.name == filename for s in design.sources):
        raise ValueError(f"unknown mutation target {filename}")
    for name, value in design.params.items():
        command.extend(["-P", f"{name}={value}"])
    return command


def refusal(result, code):
    if result.returncode != 1 or result.stdout or not re.match(
            rf"[\w.]+\.xdl:\d+:\d+: {code}: ", result.stderr):
        raise ValueError(f"expected {code}, got {result.returncode}, {result.stderr[:300]}")
    return result.stderr.splitlines()[0]


def reject(work, compiler):
    failures = {}
    for name, (design, file, code, *edits) in INVALID.items():
        case = work / name
        case.mkdir()
        command = project(case, compiler, design, file, *edits)
        errors = set()
        for target in FORMATS:
            errors.add(refusal(invoke(case, command, "--emit", target, "-o", "bad"), code))
            if (case / "bad").exists():
                raise ValueError(f"{name}: published output on error")
        if len(errors) != 1:
            raise ValueError(f"{name}: inconsistent errors: {errors}")
        failures[name] = errors.pop()
    return failures


def trace(result, design, events, known, fault):
    if fault:
        n, key, want, got = fault
        error = f": E_MISMATCH: event {n} signal={key} expected={want} actual={got} inputs="
        if result.returncode != 1 or error not in result.stderr:
            raise ValueError(f"{design.name}: expected {error}, got {result.stderr[:400]}")
        lines = result.stdout.splitlines()
        count = n-1
    else:
        lines = success(result).splitlines()
        count = len(events)
        _check(lines.pop(), dict(checked=count, events=count, engine="interpreter", status="ok"), "summary")
    if len(lines) != count:
        raise ValueError(f"{design.name}: expected {count} rows, got {len(lines)}")
    for i, line in enumerate(lines, 1):
        after = events[i-1][1]
        if known:
            after = {k: dict(known=(1 << design.outputs[k])-1, value=v) for k, v in after.items()}
        _check(line, dict(event=i, after=after), f"{design.name} event {i}")


def simulate(work, command, design, events, fault=None):
    vector = work / "events.jsonl"
    with vector.open("w") as output:
        for pins, expected in events:
            print(json.dumps(dict(inputs=pins, expect=expected), separators=(",", ":")), file=output)
    options = ["--events", vector.name, "--batch-size", "127"]
    first = invoke(work, command, *options, timeout=90)
    trace(first, design, events, False, fault)
    if fault:
        return dict(first=first.stderr.strip(), inputs=events[fault[0]-1][0])
    trace(invoke(work, command, *options, "--known-bits", timeout=90), design, events, True, None)
    # Before any reset, with both domains paused, no output bit is known.
    initial = work / "power-on.jsonl"
    initial.write_text(json.dumps(dict(inputs=events[0][0] | {"rst_n": 1}))+"\n")
    power, summary = success(invoke(work, command, "--events", initial.name, "--known-bits")).splitlines()
    unknown = {key: dict(known=0, value=0) for key in design.outputs}
    _check(power, dict(event=1, after=unknown), "initial")
    _check(summary, dict(events=1, checked=0, engine="interpreter", status="ok"), "initial summary")
    implicit = refusal(invoke(work, command, "--sim", vector.name), "E_TARGET")
    orc = refusal(invoke(work, command, *options, "--engine", "orc"), "E_TARGET")
    return dict(events_sha256=digest(vector), initial_unknown_bits=sum(design.outputs.values()),
                implicit=implicit, orc=orc)
