"""One reset image. Verification uses all words, including padding."""
from hashlib import sha256
from pathlib import Path
import re
from struct import pack, pack_into

from ...r6c import firmware as base
from ...r7 import generate

HERE = Path(__file__).resolve().parent
TX = b"R8\n"
BASE, SIZE, DATA = base.BASE, base.SIZE, base.DATA
SRC, DST, LENGTH = base.SRC, base.DST, base.LENGTH
IRQ_COUNT, ERROR_COUNT, EXIT = base.IRQ_COUNT, base.ERROR_COUNT, base.EXIT
HANDLER, FINISH = base.HANDLER, base.FINISH
MRET_PC = BASE + 0x250
RESULT_PC, STOP = BASE+0x3f0, BASE+0x3f4
UART, GPIO, WATCHDOG, RESULT = 0x2010, 0x2014, 0x2018, 0x201c
FIRST, LAST = 0xc0804000, 0x3cc3a53f
PIN = "bbc8a9a7504c8a2fe10b7ebe1c899fb0dd0698b71a0bb8625704ef28e9fd3f66"


def data():
    return generate.data()


def expected():
    ram = bytearray(base.data())
    ram[DST-DATA:DST-DATA+LENGTH] = ram[SRC-DATA:SRC-DATA+LENGTH]
    pack_into("<4I", ram, IRQ_COUNT-DATA, 1, 0, 0, 1)
    return bytes(ram)


def image():
    text = (HERE/"boot.hex").read_text(encoding="ascii")
    if not re.fullmatch(r"(?:[0-9a-f]{8}\n){256}", text):
        raise ValueError("invalid R8 ROM word list")
    rom = pack("<256I", *(int(line, 16) for line in text.splitlines()))
    if sha256(rom).hexdigest() != PIN:
        raise ValueError("unexpected R8 ROM digest")
    return rom


def _compile(work):
    from ...rv32.__main__ import run
    from ...stage5.runner import edit

    work.mkdir(parents=True, exist_ok=True)
    original = (base.HERE/"copy.S").read_text()
    source = edit(original, "    lui     s1, 0x80004", "    jal     zero, .Lboot\n.Lcontinue:")
    source = edit(source, "    jal     zero, stop", "    jal     zero, .Lreport")
    (work/"boot.S").write_text(source + "\n" + (HERE/"io.S").read_text())
    run(work, "clang", "--target=riscv32-unknown-elf", "-march=rv32i_zicsr", "-mabi=ilp32",
        "-mno-relax", "-DRACE=0", "-DRETRY=0", "-c", "boot.S", "-o", "boot.o")
    run(work, "ld.lld-21", "-m", "elf32lriscv", "--no-relax", "-T", base.HERE/"link.ld",
        "boot.o", "-o", "boot.elf")
    info = run(work, "llvm-readelf", "-h", "-A", "boot.elf")
    if not re.search(rf"Entry point address:\s+{BASE:#x}$", info, re.M):
        raise ValueError("unexpected RV32 reset PC")
    if not re.search(r"Value: rv32i2p1_zicsr2p0$", info, re.M):
        raise ValueError("unexpected RV32 ISA")
    run(work, "llvm-objcopy", "-O", "binary", "boot.elf", "boot.bin")
    text = (work/"boot.bin").read_bytes()
    if len(text) != STOP-BASE+4:
        raise ValueError("unexpected ROM extent")
    return text.ljust(SIZE, b"\0")


def build(work):
    result = _compile(Path(work))
    for i, (actual, want) in enumerate(zip(result, image(), strict=True)):
        if actual != want:
            raise ValueError(f"R8 ROM mismatch at {BASE+i:#x}")
    return result
