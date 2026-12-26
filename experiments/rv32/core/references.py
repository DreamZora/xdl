"""Optionally replay R0 and the R2 boundary program on Sail and PicoRV32."""

import argparse
from pathlib import Path
import struct
from tempfile import TemporaryDirectory

from ..__main__ import HERE, check_bytes, read_ram, replay, run
from ..contract import BASE, SIZE, STOP, compare
from ..traces import pico_trace, sail_trace
from .variants import FINAL, IMAGE, WORDS, expected


def build(work: Path, linker: str) -> None:
    text = ", ".join(hex(word) for word in WORDS)
    (work / "variant.S").write_text(
        f".section .text\n.globl _start\n_start:\n.word {text}\n"
        ".section .data\n.word 0xdeadbeef, 0x55aa55aa, 0, 0xaa55aa55\n")
    run(work, "clang", "--target=riscv32-unknown-elf", "-march=rv32i", "-mabi=ilp32",
        "-mno-relax", "-c", "variant.S", "-o", "variant.o")
    run(work, linker, "-m", "elf32lriscv", "--no-relax", "-T", HERE / "link.ld",
        "variant.o", "-o", "variant.elf")
    run(work, "llvm-objcopy", "-O", "binary", "variant.elf", "image.bin")
    image = (work / "image.bin").read_bytes().ljust(SIZE, b"\0")
    check_bytes("variant image", IMAGE, image)
    words = struct.iter_unpack("<I", image)
    (work / "initial.hex").write_text("".join(f"{word:08x}\n" for word, in words))


def check(work: Path, pico: Path, linker: str) -> None:
    # R0 checks all six tool versions, source and licence pins, and the Sail ISA.
    (work / "r0").mkdir()
    replay(work / "r0", pico, linker)
    print("R0 reference checks passed")
    build(work, linker)
    rows = expected()
    bus = [row.memory for row in rows if row.memory]
    if (len(rows), len(bus)) != (12, 4):
        raise ValueError("expected 12 commits and four data transfers")

    # The extra fetch independently determines the exit store's next PC.
    run(work, "sail_riscv_sim", "--config", "r0/sail.json", "--inst-limit", "13",
        "--dump-memory", "sail", "--trace-instr", "--trace-gpr", "--trace-mem",
        "--trace-output", "sail.trace", "variant.elf")
    trace = sail_trace((work / "sail.trace").read_text())
    compare(rows, trace[:-1])
    if (trace[-1].order, trace[-1].insn) != (len(rows), WORDS[-1]):
        raise ValueError(f"unexpected Sail stop instruction {trace[-1]}")
    check_bytes("Sail", FINAL, (work / "sail.0x80000000.bin").read_bytes())

    # Retain R0's exact monitor and core parameters, changing only the stop PC.
    tb = (HERE / "pico_tb.sv").read_text()
    old = f"next_pc == BASE + {STOP - BASE}"
    if tb.count(old) != 1:
        raise ValueError("expected one R0 stop condition")
    new = f"next_pc == BASE + {rows[-1].next_pc - BASE}"
    (work / "variant_tb.sv").write_text(tb.replace(old, new))
    run(work, "iverilog", "-g2012", "-DRISCV_FORMAL", "-s", "pico_tb", "-o",
        "pico", pico / "picorv32.v", "variant_tb.sv")
    for wait in (0, 2):
        actual, accesses, cycles = pico_trace(run(work, "vvp", "pico", f"+wait={wait}"))
        compare(rows, actual)
        if accesses != bus:
            raise ValueError(f"PicoRV32 wait={wait}: expected {bus}, got {accesses}")
        check_bytes("PicoRV32", FINAL, read_ram(work))
        (work / "final.hex").unlink()
        print(f"R2 variant +wait={wait}: PicoRV32 {cycles} cycles, {len(rows)} commits, "
              f"{len(bus)} transfers, {SIZE} bytes match Sail and oracle")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pico", type=Path, required=True, help="pinned picorv32 checkout")
    parser.add_argument("--linker", default="ld.lld-21")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        check(Path(tmp), args.pico.resolve(), args.linker)


if __name__ == "__main__":
    main()
