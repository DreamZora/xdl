"""Compare same-cycle RTL with matched inputs and state points in Yosys.

Checks the concrete specializations below with common state encoding. There is
no retiming or four-state comparison. Shared frontend bugs still need oracles.
"""

from pathlib import Path
import subprocess
import tempfile

from . import cases_blink, cases_comb, cases_flow, cases_fsm, cases_seq
from .frontend import compile_source
from .verify_rtl import ROOT, run


def compare(work, gold, gate):
    if (gold.inputs, gold.outputs, gold.domains, gold.latch, gold.owners) != (
        gate.inputs, gate.outputs, gate.domains, gate.latch, gate.owners
    ):
        raise ValueError("different interface, clock or reset")
    (work / "a.sv").write_text(gold.rtl())
    (work / "b.sv").write_text(gate.rtl())
    run(work, "yosys", "-q", "-p",
        f"read_verilog -sv a.sv; rename {gold.name} gold; "
        f"read_verilog -sv b.sv; rename {gate.name} gate; "
        "proc; opt_clean; equiv_make gold gate equiv; hierarchy -top equiv; "
        "equiv_simple; equiv_status -assert")


def negative_control(work):
    path = ROOT / "examples" / "arbiter"
    gold = compile_source((path / "next.xdl").read_text())
    source = (path / "step.xdl").read_text()
    swapped = source.replace("emit (won_a, won_b)", "emit (won_b, won_a)")
    if swapped == source:
        raise ValueError("arbiter mutation no longer matches the source")
    try:
        compare(work, gold, compile_source(swapped))
    except RuntimeError as exc:
        if "unproven $equiv" not in str(exc):
            raise
        return
    raise ValueError("swapped arbiter grants passed equivalence")


def verify(work):
    counts = {}
    for group in (cases_comb, cases_blink, cases_seq, cases_fsm, cases_flow):
        for circuit, params, _ in group.cases():
            path = ROOT / "examples" / circuit
            for variant in ("next", "clocked", "step"):
                try:
                    design = compile_source((path / f"{variant}.xdl").read_text(), params)
                    if design.variant != variant:
                        raise ValueError(f"parsed as {design.variant}")
                    if variant == "next":
                        gold = design
                    else:
                        compare(work, gold, design)
                except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
                    raise SystemExit(f"{circuit}/{variant} {params}: {exc}") from exc
            counts[circuit] = counts.get(circuit, 0) + 1
    print(f"{len(counts)} circuits, {sum(counts.values())} configurations, "
          f"{2 * sum(counts.values())} equivalence checks passed")
    negative_control(work)
    print("Negative control: swapped arbiter grants rejected")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        verify(Path(tmp))
