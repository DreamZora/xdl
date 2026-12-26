"""Inject real leaf faults and require one pinned first mismatch on every path."""
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ..stage5.runner import edit
from ..stage6a.oracle import vectors_text
from ..stage7a.runner import invoke, success
from ..syntax.check import packed, simulate
from ..syntax.verify_rtl import ToolFailure, write_dut
from .replay import command, leaf


@dataclass(frozen=True)
class Fault:
    old: str
    new: str
    sample: int
    pin: str
    expected: int
    actual: int
    phase: str = "after"
    child: str = ""


FAULTS = {
    "AxiApb": {
        "ignore_stall": Fault("let complete = access & pready", "let complete = access",
                              5, "rvalid", 0, 1),
        "swallow_error": Fault("pslverr ? 2 : 0", "0", 56, "rresp", 2, 0),
    },
    "ApbUart": {
        "repeat_tx": Fault("shift ? rear :", "shift ? front :", 137, "tx", 1, 0, child="Fifo2"),
        "stale_rx": Fault("(complete & !full)", "(complete & !valid)", 490, "prdata", 0x3C, 0xA5),
    },
    "ApbGpio": {
        "byte_mask": Fault("bit_at(pstrb, 1)", "bit_at(pstrb, 0)",
                           12, "gpio_out", 0xCAFEBA69, 0xCAFE4769),
    },
    "ApbPwm": {
        "extra_tick": Fault("position < duty", "position <= duty", 6, "pwm", 0, 1),
    },
    "ApbTimer": {
        "lost_expiry": Fault("expire | (done & !clear)", "(expire | done) & !clear",
                             10, "timer_irq", 1, 0),
    },
    "ApbSpi": {
        "falling_sample": Fault("toggle & !level", "toggle & level",
                                91, "prdata", 0x96, 0x69, "before"),
    },
    "ApbI2c": {
        "ignore_stretch": Fault("(phase == RISE) & scl_in", "(phase == RISE)", 30, "scl_low", 0, 1),
    },
    "ApbWatchdog": {
        "early_reset": Fault("count == 1", "count == 2", 6, "wd_reset", 0, 1),
    },
}


def _check(work, ports, binaries, rows, fault):
    args = command(work, ports.name)
    n, pin = fault.sample, fault.pin
    prefix = rows[:n]
    if prefix[-1][1 if fault.phase == "after" else 2][pin] != fault.expected:
        raise ValueError(f"{ports.name}: independent expectation changed at {n} {pin}")
    (work / "fault.jsonl").write_text(vectors_text(SimpleNamespace(vectors=prefix)))
    marker = (f"E_MISMATCH: sample {n} phase={fault.phase} signal={pin} "
              f"expected={fault.expected} actual={fault.actual} inputs=")
    for engine, binary in binaries.items():
        bad = invoke(work, [binary, *args], "--engine", engine, "--sim", "fault.jsonl")
        if (bad.returncode != 1 or len(bad.stdout.splitlines()) != n - 1
                or not bad.stderr.startswith(ports.name + ".xdl:") or marker not in bad.stderr):
            raise ValueError(f"{engine} {ports.name}: expected {marker}, got {bad.stderr[:300]}")

    width = ports.outputs[pin]
    label = "before" if fault.phase == "before" else "expected"
    inputs = packed({k: w for k, w in ports.inputs.items() if k != "clk"}, prefix[-1][0])
    marker = (f"sample {n}: {pin}={fault.actual:0{width}b} "
              f"{label}_{pin}={fault.expected:0{width}b} inputs={inputs}")
    for target in ("sv", "v"):
        rtl = success(invoke(work, [binaries["interpreter"], *args], "--emit", target))
        write_dut(work, rtl, target)
        try:
            simulate(work, ports, prefix, target)
        except ToolFailure as exc:
            if exc.tool != "vvp" or exc.code != 1 or marker not in str(exc):
                raise
        else:
            raise ValueError(f"{target} {ports.name}: missed {marker}")


def mutations(work, unit, binaries, *, cases=FAULTS, directory="mcu"):
    """Recreate each mutant separately, preserving all normal replay artifacts."""
    rows, _ = unit.suite()
    top = next(iter(unit.GRAPH))
    results = {}
    for name, fault in cases[top].items():
        with TemporaryDirectory(dir=work) as tmp:
            folder = Path(tmp)
            ports, _, _ = leaf(folder, unit, directory=directory)
            source = folder / f"{fault.child or top}.xdl"
            original = source.read_text()
            source.write_text(edit(original, fault.old, fault.new))
            _check(folder, ports, binaries, rows, fault)
            line = original[:original.index(fault.old)].count("\n") + 1
            results[name] = dict(injected_at=f"{source.name}:{line}", sample=fault.sample,
                                 phase=fault.phase, signal=fault.pin, expected=fault.expected,
                                 actual=fault.actual)
    return results
