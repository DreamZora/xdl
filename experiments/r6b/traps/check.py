"""Bind the independent pin plan to the real pipeline and existing machine-state leaf."""
from collections import Counter
from types import SimpleNamespace

from ...baselines import runner
from ...interrupts.local import GRAPH as BASELINE
from ...round2.enable.check import hardware
from ..model import Core
from . import INPUTS, OUTPUTS, plan

TOP = "PipeCore32"
GRAPH = {TOP if name == "IrqCore32" else name: edges for name, edges in BASELINE.items()}
SOURCES = [f"examples/rv32/{name}.xum" for name in GRAPH]
VECTORS = "b238b3e8afda347d86ffa0a8ed972caced40149e0049b62974755d445f8025b5"
FIRST = {
    "no_prefetch_irq": (16, "before", "pc", 0x80000014, 0),
    "consume_old_error": (16, "after", "req_valid", 1, 0),
    "wrong_vector": (16, "after", "addr", 16, 0x80000014),
    "wrong_priority": (16, "after", "mcause", 0x8000000B, 0x80000003),
    "no_return_enable": (19, "after", "req_valid", 0, 1),
    "save_offered": (53, "after", "mepc", 0x80000018, 0x80000014),
    "withdraw_on_stall": (53, "before", "req_valid", 1, 0),
    "misreport_store": (293, "after", "mcause", 7, 5),
    "ignore_alignment": (325, "after", "req_valid", 0, 1),
}


def reference(script):
    machine = Core()
    events = Counter()
    entries = []
    for n, (pins, post, pre) in enumerate(script.rows, 1):
        _, after, before = machine.step(pins)
        if (n > 1 and before != pre) or after != post:
            raise ValueError(f"hand schedule and independent ISA model disagree at sample {n}")
        if pins["rst"]:
            events["reset"] += 1
            continue
        for key in ("retire", "interrupt", "trap", "csr_read", "csr_write", "rd_we"):
            events[key] += pre[key]
        if pre["trap"]:
            entries.append(dict(sample=n, pc=pre["pc"], cause=post["mcause"],
                                mepc=post["mepc"], mtval=post["mtval"]))
        if pre["req_valid"] and pins["req_ready"]:
            events["fetch" if pre["fetch"] else "store" if pre["write_en"] else "load"] += 1
        if pre["wmask"]:
            events["retired_stores"] += 1
        if pre["rmask"]:
            events["retired_loads"] += 1
    return dict(samples=len(script.rows), starts=script.start, events=dict(events), entries=entries)


def positive(engines, quick):
    script = plan()
    result = reference(script)
    spec = SimpleNamespace(SOURCES=SOURCES, GRAPH=GRAPH, INPUTS=INPUTS, OUTPUTS=OUTPUTS)
    case = runner.interface(spec, script.rows)
    result.update(runner.execute(spec, case, engines, quick=True))
    if result["vectors_sha256"] != VECTORS:
        raise ValueError("scheduled samples changed")
    if not quick:
        result.update(hardware(spec, case, engines["interpreter"]))
    return result


def faults(engines):
    core, csr = TOP+".xum", "IrqCsr.xum"
    changes = {
        "no_prefetch_irq": (core, "boundary = fresh | arbitrate", "boundary = fresh"),
        "consume_old_error": (core, "let discard = killed | (arbitrate & csr.interrupt)",
                              "let discard = killed"),
        "wrong_vector": (core, "drain ? (csr.interrupt ? csr.mtvec : ip)", "drain ? ip"),
        "wrong_priority": (csr, "2147483659", "2147483651"),
        "no_return_enable": (csr, "(commit & returning) ? mpie", "(commit & returning) ? 0"),
        "save_offered": (core, "trap_pc = ip", "trap_pc = held ? offered_pc : ip"),
        "withdraw_on_stall": (core, "(fresh & !csr.interrupt) | held",
                              "(fresh | held) & !csr.interrupt"),
        "misreport_store": (core, "store ? 7 : 5", "store ? 5 : 5"),
        "ignore_alignment": (core, "memory & !lane.aligned", "store & !lane.aligned"),
    }
    if changes.keys() != FIRST.keys():
        raise ValueError("faults and expected first differences disagree")
    spec = SimpleNamespace(SOURCES=SOURCES, GRAPH=GRAPH, INPUTS=INPUTS, OUTPUTS=OUTPUTS,
                           FAULTS={k: (*edit, FIRST[k]) for k, edit in changes.items()})
    case = runner.interface(spec, plan().rows)
    return {key: runner.execute(spec, case, engines, quick=True, name=key) for key in changes}
