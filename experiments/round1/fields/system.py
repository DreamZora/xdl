"""Retain the original firmware and observation points in temporary MCU projects."""
from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory

from ...interrupts import audit, firmware, generate, system
from ...machine import audit as trap_audit, firmware as traps, csr
from ...machine import generate as trap_generate, system as trap_system
from ...mcu import replay
from ...tiny_tpu.pe.__main__ import FAULTS, project, vectors
from ...tiny_tpu.replay import interpret
from . import Write, lower
from .cases import TRIALS, Trial
from .check import replace_update


def pe(work, binary):
    _, src, new, fault = FAULTS["new_weight"]
    rows = list(vectors("Pe", False))
    command = project(work, binary, "Pe", None)
    original = interpret(work, command, rows, None)
    path = work / "Pe.xdl"
    text = path.read_text()
    old = "next weight = load_weight ? weight_in : weight"
    step = lower("weight", 8, Write(1, "load_weight", 255, "weight_in"))
    if old != step.replace("(load_weight)", "load_weight") or text.count(old) != 1:
        raise ValueError("unexpected dependency for a simple weight load")
    path.write_text(text.replace(old, step))
    if interpret(work, command, rows, None) != original:
        raise ValueError("weight update changed timed behavior")
    project(work, binary, "Pe", (src, new))
    interpret(work, command, rows, fault)
    print("Pe", len(rows), "events", fault, flush=True)


def board(work, binary, profile):
    if profile == "traps":
        design = trap_generate.project(work, profile)
        image, _ = traps.build(work / "fw", 0x1000)
        rows = trap_system.trace(image, 0x1000)
        vector = Trial(csr, "next vector = (update & vector_sel) ? (data & 4294967292) : vector",
                        32, (Write(1, "update & vector_sel", 0xfffffffc, "data"),))
        sources = {vector.top: vector}

        def verify(observed):
            return trap_audit.audit(observed, image, 0x1000)
    else:
        design = generate.project(work, profile)
        polling = profile == "poll"
        image, _ = firmware.build(work / "fw", 0x1000, polling=polling)
        rows = system.trace(image, 0x1000)
        sources = {trial.top: trial for trial in TRIALS if trial.top in design[1]}

        def verify(observed):
            return audit.audit(observed, image, 0x1000, polling)

    if len(sources) != (1 if profile == "traps" else 4):
        raise ValueError(f"{profile}: missing trial sources")

    def observed():
        value, _ = replay.run(work, {"interpreter": binary}, design, rows, quick=True, audit=verify)
        return value["observations"], value["vectors_sha256"]

    baseline = observed()
    for name, trial in sources.items():
        path = work / (name + ".xdl")
        text = path.read_text()
        source = replace_update(text, trial, trial.candidate())
        if source == text or source != replace_update(text, trial, trial.library()):
            raise ValueError(f"{profile}: failed library comparison for {name}")
        path.write_text(source)
        if observed() != baseline:
            raise ValueError(f"{profile}: changed firmware observations for {name}")
        path.write_text(text)
    print(profile, len(rows), "samples", list(sources), flush=True)


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    binary = cli.parse_args().compiler.resolve(strict=True)
    with TemporaryDirectory() as tmp:
        pe(Path(tmp), binary)
    for profile in ("traps", "irq", "poll"):
        with TemporaryDirectory() as tmp:
            board(Path(tmp), binary, profile)


if __name__ == "__main__":
    main()
