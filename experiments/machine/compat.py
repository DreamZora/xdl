"""Replay the R3 program schedules and reinterpret their 26 stop cases as traps."""
import shutil

from ..rv32.contract import BASE, SIZE
from ..rv32.core import oracle
from ..rv32.isa import cases
from ..rv32.isa.__main__ import programs
from . import csr

EXTRA = dict(trap=0, csr_read=0, csr_write=0, **csr.RESET)


def exception(case, pc, word):
    """Review the R3 program operands, without mapping a local stop code to mcause."""
    end = BASE + SIZE
    special = {
        "ecall": (11, 0), "not_taken": (11, 0),
        "ebreak": (3, pc), "fence_fields": (3, pc),
        "jal_align": (0, BASE+2), "jalr_align": (0, BASE+14),
        "taken_align": (0, BASE+2),
        "lh_align": (4, BASE+1), "sh_align": (6, BASE+1),
        "lw_align": (4, BASE+2), "sw_align": (6, BASE+2),
        "fetch_end": (1, end), "lb_x0_error": (5, end+3),
        "sb_error": (7, end+3), "sh_error": (7, end+2), "sw_error": (7, end),
    }
    if case.name in special:
        return special[case.name]
    if case.fault != 1:
        raise ValueError(f"unreviewed R3 stop {case.name}")
    return 2, word


def append(rows, case):
    old, memory = oracle.vectors(case, None)
    rows.append((oracle.RESET, old[0][1] | EXTRA, rows[-1][1] if rows else oracle.IDLE | EXTRA))
    normal = old[1:-3] if case.fault else old[1:]
    rows.extend((pins, after | EXTRA, pre | EXTRA) for pins, after, pre in normal)
    if case.fault:
        # Replace the first STOP observation with the entry cycle, discard
        # the old permanent halt, and check the first handler fetch address.
        pins, stop, pre = old[-3]
        entering = stop | EXTRA | dict(fault=0, trap=1)
        pc, word = stop["pc"], stop["insn"]
        cause, value = exception(case, pc, word)
        rows.append((pins, entering, pre | EXTRA))
        fetch = oracle.request(BASE, fetch=1) | EXTRA | dict(mepc=pc, mcause=cause, mtval=value)
        rows.append((old[-2][0], fetch, entering))
        memory.update(pc=pc, cause=cause, mtval=value)
    return memory


def suite(work):
    linker = "ld.lld-21" if shutil.which("ld.lld-21") else "ld.lld"
    inputs, metadata, _, counts = programs(work, linker, None)
    inputs.extend(cases.stops())
    rows, checks = [], {}
    for case in inputs:
        checks[case.name] = append(rows, case)
    return rows, dict(programs=metadata, cases=checks, instructions=sorted(counts),
                      commits=sum(pre["retire"] for _, _, pre in rows[1:]),
                      traps=sum(pre["trap"] for _, _, pre in rows[1:]))
