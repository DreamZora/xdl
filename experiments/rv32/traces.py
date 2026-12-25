"""Read only the fixed R0 trace formats. Unrecognised records are errors."""

from dataclasses import replace
import re

from .contract import Commit, STOP


def sail_trace(text: str) -> list[Commit]:
    rows = []
    for line in text.splitlines():
        if not line or re.fullmatch(r"mem\[X,0x[\da-fA-F]+\] -> 0x[\da-fA-F]+", line):
            continue  # Instruction fetch granularity is implementation-specific.
        if m := re.fullmatch(r"\[(\d+)\] \[M\]: (0x\w+) \((0x\w+)\) .*", line):
            index, pc, insn = m.groups()
            if rows:
                rows[-1] = replace(rows[-1], next_pc=int(pc, 16))
            rows.append(Commit(int(index), int(pc, 16), int(insn, 16), STOP))
            continue
        if rows and (m := re.fullmatch(r"x(\d+) <- (0x\w+)", line)):
            if rows[-1].write is not None:
                raise ValueError(f"extra write at commit {rows[-1].order}")
            rows[-1] = replace(rows[-1], write=(int(m[1]), int(m[2], 16)))
            continue
        if rows and (m := re.fullmatch(r"mem\[([RW]),(0x\w+)\] (->|<-) (0x[\da-fA-F]{8})", line)):
            direction, address, arrow, value = m.groups()
            if rows[-1].memory is not None or (direction == "R") != (arrow == "->"):
                raise ValueError(f"unexpected access at commit {rows[-1].order}: {line}")
            access = (direction, int(address, 16), 15, int(value, 16))
            rows[-1] = replace(rows[-1], memory=access)
            continue
        raise ValueError(f"unknown Sail record: {line}")
    return rows


def pico_trace(text: str) -> tuple[list[Commit], list[tuple], int]:
    rows = []
    accesses = []
    cycles = None
    for line in text.splitlines():
        if not line or "$finish called at" in line:
            continue
        tag, *fields = line.split()
        if cycles is not None:
            raise ValueError(f"record after stop: {line}")
        if tag == "STOP" and len(fields) == 1:
            cycles = int(fields[0])
            continue
        data = [int(field, 16) for field in fields]  # includes no x or z
        if tag == "BUS":
            address, mask, value = data
            accesses.append(("W" if mask else "R", address, mask or 15, value))
        elif tag == "RET":
            order, pc, insn, next_pc, rd, value, read, write, address, payload = data
            if read and write:
                raise ValueError(f"simultaneous read/write in {line}")
            mem = None
            if read or write:
                mem = ("R" if read else "W", address, read or write, payload)
            rows.append(Commit(order, pc, insn, next_pc, (rd, value) if rd else None, mem))
        else:
            raise ValueError(f"unknown PicoRV32 record: {line}")
    if cycles is None or cycles <= 0:
        raise ValueError("missing PicoRV32 stop")
    return rows, accesses, cycles
