"""Compare field update alternatives with the same unaffected source and stimulus."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ...baselines import fixed, runner
from ...example_history import ROOT
from ...interrupts import controller
from ...mcu import replay
from ...stage5.runner import edit
from .cases import CSR


def prepare(work, trial):
    unit = trial.unit
    if unit is fixed:
        sources = tuple(ROOT / p for p in fixed.SOURCES)
        for path in sources:
            (work / path.name).write_bytes(path.read_bytes())
    else:
        source = {"ApbIrq": controller.source()} if unit is controller else None
        replay.leaf(work, unit, directory="rv32" if unit is CSR else "mcu", sources=source)
    top = work / (trial.top + ".xdl")
    spec = SimpleNamespace(INPUTS=unit.INPUTS, OUTPUTS=unit.OUTPUTS, GRAPH=unit.GRAPH,
                           SOURCES=[top, *sorted(set(work.glob("*.xdl")) - {top})])
    return spec, runner.interface(spec, unit.suite()[0])


def replace_update(text, trial, code):
    """Combinational bindings in current Xumi must precede all next assignments."""
    *bindings, statement = code.split("\n        ")
    modified = edit(text, trial.original, statement)
    if bindings:
        start = modified.index("        next ")
        return modified[:start] + "".join("        " + b + "\n" for b in bindings) + modified[start:]
    return modified


def faults(trial, baseline):
    """Change one policy or one priority while retaining all other assignments."""
    from dataclasses import replace
    top = trial.top
    file = top + ".xdl"
    d = {}
    if top == "IrqCsr":
        d["intent"] = (file, "source != 0", "src != 0", (3, "before", "legal", 0, 1))
        d["mask"] = (file, "(2184)", "(136)", (6, "after", "old_value", 2184, 136))
    elif top == "FixedPipe":
        d["split"] = (file, "= (move1) ? ((wide_step1", "= (valid_in) ? ((wide_step1",
                      (9, "after", "y", 0, 254))
    else:
        reverse = replace(trial, writes=tuple(replace(w, rank=-w.rank) for w in trial.writes))
        where = {"ApbIrq": (43, "after", "irq_pending", 2, 0),
                 "ApbWatchdog": (36, "after", "wd_cause", 1, 0),
                 "ApbUart": (490, "after", "prdata", 60, 0)}
        original = replace_update(baseline, trial, trial.candidate())
        changed = replace_update(baseline, trial, reverse.candidate())
        # Both changed lines implement the same timed decision. Exclude the
        # unchanged prefix from the snippet to pin the injection line.
        i = next(i for i, pair in enumerate(zip(original, changed)) if pair[0] != pair[1])
        start = original.rindex("\n", 0, i) + 1
        d["rank"] = (file, original[start:], changed[start:], where[top])
        if top == "ApbWatchdog":
            d["reload"] = (file, "& !program_period & !reload", "& !program_period",
                           (7, "after", "pslverr", 0, 1))
        if top == "ApbUart":
            d["backpressure"] = (file, "transmit & sender.ready_in", "transmit",
                                 (52, "after", "pslverr", 1, 0))
    return d


def check(trial, binaries, quick):
    with TemporaryDirectory() as tmp:
        spec, case = prepare(Path(tmp), trial)
        top = spec.SOURCES[0]
        baseline = top.read_text()
        result = {"samples": len(case.vectors),
                  "explicit": runner.execute(spec, case, binaries, quick)}
        source = replace_update(baseline, trial, trial.candidate())
        if source != replace_update(baseline, trial, trial.library()):
            raise ValueError(trial.top + ": ordered library calls and ranked fields disagree")
        top.write_text(source)
        result["ranked"] = runner.execute(spec, case, binaries, quick)
        if result["explicit"]["vectors_sha256"] != result["ranked"]["vectors_sha256"]:
            raise ValueError("changed vectors")
        if not quick:
            previous = result["explicit"]["mapping"]["state_bits"]
            if previous != result["ranked"]["mapping"]["state_bits"]:
                raise ValueError("changed register width")
        spec.FAULTS = faults(trial, baseline)
        result["faults"] = {name: runner.execute(spec, case, binaries, quick, name)
                            for name in spec.FAULTS}
        return result
