"""Public schedules and policy bindings for the first screening round."""
from collections import Counter
from types import SimpleNamespace

from ...baselines import fixed, rle
from ...interrupts import local
from .properties import Balance, Edge, Event, Hold, require_coverage

IRQ = SimpleNamespace(SOURCES=tuple(f"examples/rv32/{name}.xdl" for name in local.GRAPH),
                      suite=local.suite)
CASES = {"fixed": fixed, "rle": rle, "irq": IRQ}
TRAP = Event("trap", "before", "trap", (
    ("before", "interrupt"), ("before", "pc"), ("before", "insn"),
    ("after", "mepc"), ("after", "mcause"), ("after", "mtval")))
REQUEST = ("fetch", "addr", "write_en", "size_code", "strb", "wdata")


def edges(observed, reference):
    if not reference or not reference[0][0]["rst"]:
        raise ValueError("initial reset required")
    for i, (actual, expected) in enumerate(zip(observed, reference, strict=True), 1):
        if actual[0] != expected[0]:
            raise ValueError(f"stimulus mismatch at {i}")
        yield Edge(i, *actual), Edge(i, *expected)


def control(observed, reference):
    offer = Hold("req_valid", "req_ready", REQUEST)
    counts = Counter(stalls=0, traps=0, irq=0, exceptions=0, cancelled_trap=0, retire=0)
    for edge, ref in edges(observed, reference):
        reset = edge.pins["rst"]
        counts["stalls"] += offer.step(edge, reset)
        if reset:
            if edge.sample > 1:
                counts["cancelled_trap"] += edge.before["trap"]
            continue
        if edge.before["trap"]:
            edge.check("exclusive", "before", "retire", 0)
        counts["retire"] += edge.before["retire"]
        if TRAP.compare(edge, ref):
            counts["traps"] += 1
            counts["irq" if edge.before["interrupt"] else "exceptions"] += 1
    require_coverage(counts)
    return dict(counts)


def stream(observed, reference, variable):
    payload = ("data_out", "length_out", "last_out") if variable else ("seq_out", "y")
    offer = Hold("valid_out", "ready_out", payload)
    events = [Event("output", phase, "valid_out", tuple((phase, field) for field in payload))
              for phase in ("before", "after")]
    score = Balance(rle.DRAIN_BOUND if variable else fixed.LATENCY)
    closed = False
    counts = Counter(stalls=0, transfers=0, cancelled=0, drained=0)
    for edge, ref in edges(observed, reference):
        pins = edge.pins
        if pins["rst"]:
            offer.step(edge, True)
            score.reset()
            closed = False
            edge.check("cancel", "after", "valid_out", 0)
            continue
        for event in events:
            phase = event.phase
            edge.check("backpressure", phase, "ready_in", ref.read(phase, "ready_in"))
            if phase == "after":
                counts["stalls"] += offer.step(edge, False)
            event.compare(edge, ref)
        take = pins["valid_in"] and edge.before["ready_in"]
        send = pins["ready_out"] and edge.before["valid_out"]
        if take:
            closed = not variable or pins["last_in"]
        weight = edge.before["length_out"] if variable else 1
        if send and not weight:
            raise ValueError(f"empty transfer at {edge.sample}")
        counts["transfers"] += send
        drain = closed and pins["ready_out"] and not pins["valid_in"]
        score.step(edge.sample, take, weight if send else 0, drain)
    counts.update(cancelled=score.cancelled, drained=score.drains)
    if score.status() != "observed":
        raise ValueError(f"progress {score.status()}: {score.pending} pending")
    require_coverage(counts)
    return dict(counts, accepted=score.received, delivered=score.delivered,
                max_wait=score.max_wait)


def monitor(name, observed, reference):
    if name == "irq":
        return control(observed, reference)
    if name not in ("fixed", "rle"):
        raise ValueError(name)
    return stream(observed, reference, name == "rle")
