"""Compare same-cycle RTL with matched inputs and state points in Yosys.

Checks the concrete specializations below with common state encoding. There is
no retiming or four-state comparison. Shared frontend bugs still need oracles.
"""

from pathlib import Path
import subprocess
import tempfile

from .frontend import compile_source
from .suite import VARIANTS, cases
from .verify_rtl import ROOT, ToolFailure, run, target_arg, yosys_read


def compare(work, gold, gate, target="sv", other=None):
    if (gold.inputs, gold.outputs, gold.domains, gold.latch, gold.owners) != (
        gate.inputs, gate.outputs, gate.domains, gate.latch, gate.owners
    ):
        raise ValueError("different interface, clock or reset")
    other = target if other is None else other
    (work / f"a.{target}").write_text(gold.rtl(target=target))
    (work / f"b.{other}").write_text(gate.rtl(target=other))
    run(work, "yosys", "-q", "-p",
        f"{yosys_read(target, 'a')}; rename {gold.name} gold; "
        f"{yosys_read(other, 'b')}; rename {gate.name} gate; "
        "proc; opt_clean; equiv_make gold gate equiv; hierarchy -top equiv; "
        "equiv_simple; equiv_status -assert")


def negative_control(work, target="sv"):
    path = ROOT / "examples" / "arbiter"
    gold = compile_source((path / "next.xdl").read_text())
    source = (path / "step.xdl").read_text()
    swapped = source.replace("emit (won_a, won_b)", "emit (won_b, won_a)")
    if swapped == source:
        raise ValueError("arbiter mutation no longer matches the source")
    try:
        compare(work, gold, compile_source(swapped), target)
    except ToolFailure as exc:
        if exc.tool != "yosys" or exc.code != 1 or "unproven $equiv" not in str(exc):
            raise
        return
    raise ValueError("swapped arbiter grants passed equivalence")


def verify(work, target="sv"):
    counts = {}
    for circuit, params, _ in cases():
        path = ROOT / "examples" / circuit
        for variant in VARIANTS:
            try:
                design = compile_source((path / f"{variant}.xdl").read_text(), params)
                if design.variant != variant:
                    raise ValueError(f"parsed as {design.variant}")
                if variant == "next":
                    gold = design
                else:
                    compare(work, gold, design, target)
            except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
                raise SystemExit(f"{circuit}/{variant} {params}: {exc}") from exc
        counts[circuit] = counts.get(circuit, 0) + 1
    print(f"{len(counts)} circuits, {sum(counts.values())} configurations, "
          f"{2 * sum(counts.values())} equivalence checks passed")
    negative_control(work, target)
    print("Negative control: swapped arbiter grants rejected")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        verify(Path(tmp), target_arg(__doc__))
