"""Attach each exported Trial to one shared Core32 and check its live bus traffic."""

from pathlib import Path

from ...rv32.core.oracle import GRAPH, OUTPUTS
from ...syntax.verify_rtl import ROOT, check_language, run as invoke
from .expected import WORDS, schedule

PINS = (*OUTPUTS, "rsp_valid", "rsp_error", "rdata", "req_ready", "ack", "err",
        "read_byte", "irq", "ram")


def build(xumi: Path, work: Path) -> Path:
    sources = ROOT / "examples/rv32"
    libs = [arg for name in GRAPH if name != "Core32" for arg in ("--lib", f"{name}.xum")]
    core = work / "Core32.v"
    core.write_text(invoke(sources, xumi.resolve(), "Core32.xum", *libs, "--emit", "v"))
    check_language(work, "v", "Core32")
    return core


def check(lines, case, cycle, after, expected):
    where = f"{case} cycle {cycle} {'after' if after else 'before'}"
    row = next(lines, "").split()
    if row[:3] != ["pins", str(cycle), str(after)] or len(row) != 3 + len(PINS):
        raise ValueError(f"{where}: malformed or missing observation: {row}")
    result = {}
    for name, field in zip(PINS, row[3:]):
        if "x" in field.lower() or "z" in field.lower() or int(field, 16) != expected[name]:
            raise ValueError(f"{where}: {name}=0x{field}, expected 0x{expected[name]:x}")
        result[name] = int(field, 16)
    return result


def run(rtl: Path, case: str, core: Path, work: Path) -> dict:
    rows = list(schedule(case))
    (work / "rom.hex").write_text("".join(f"{word:08x}\n" for word in WORDS[case]))
    (work / "allow.bin").write_text("".join(f"{allow}\n" for allow, _, _ in rows))
    invoke(work, "iverilog", "-g2012", "-s", "cpu_bench", "-o", "cpu.vvp",
           f"-Pcpu_bench.WORDS={len(WORDS[case])}", f"-Pcpu_bench.CYCLES={len(rows)}",
           core.resolve(), rtl.resolve(), Path(__file__).with_name("bench.sv").resolve())
    trace = invoke(work, "vvp", "cpu.vvp")
    (work / "cpu.log").write_text(trace)
    lines = (line for line in trace.splitlines() if line.startswith("pins "))
    retired = waits = reads = writes = errors = 0
    irq_edges = []
    for cycle, (_, before, after) in enumerate(rows):
        if before is not None:
            pre = check(lines, case, cycle, 0, before)
            retired += pre["retire"]
            waits += pre["req_valid"] and not pre["req_ready"]
            if pre["ack"]:
                if pre["err"]:
                    errors += 1
                elif pre["write_en"]:
                    writes += 1
                else:
                    reads += 1
        post = check(lines, case, cycle, 1, after)
        if before is not None and pre["irq"] != post["irq"]:
            irq_edges.append(cycle)
    if next(lines, None) is not None:
        raise ValueError(f"{case}: extra observations after final cycle")
    return dict(samples=len(rows), retired=retired, waits=waits, reads=reads, writes=writes,
                irq_edges=irq_edges, ram=post["ram"], errors=errors, fault=post["fault"])
