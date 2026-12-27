"""Frozen 1 KiB RV32I program for the two consecutive N4a tasks."""
from hashlib import sha256
from pathlib import Path
from struct import pack

HERE = Path(__file__).resolve().parent
BASE = 0x80000000
FINISH = BASE + 0x280
STOP = BASE + 0x284
RAM = EXIT = 0x80001000
DEVICE = 0x40000000
UART = 0x1000
SIZE = 1024
TEXT = STOP + 4 - BASE
PIN = "ee03e8b83bc2927135e7e51cf682d36d62678104ad104010884de1ac2ad14ed9"


def image() -> bytes:
    """Load reviewed word-oriented hex without any toolchain dependency."""
    words = (HERE / "poll.hex").read_text(encoding="ascii").splitlines()
    if len(words) != SIZE // 4 or any(len(word) != 8 for word in words):
        raise ValueError("poll.hex requires 256 eight-digit words")
    rom = pack("<256I", *(int(word, 16) for word in words))
    if sha256(rom).hexdigest() != PIN:
        raise ValueError("N4a ROM digest mismatch")
    return rom


def build(work: Path, linker="ld.lld-21") -> bytes:
    """Rebuild in the caller's directory and verify the complete linked text."""
    from ...mcu.firmware import verify
    from ...rv32.__main__ import run
    from ...rv32.isa.build import FLAGS, audit

    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    run(work, "clang", *FLAGS, "-c", HERE / "poll.S", "-o", "poll.o")
    run(work, linker, "-m", "elf32lriscv", "--no-relax", "-T", HERE / "link.ld",
        "poll.o", "-o", "poll.elf")
    run(work, "llvm-objcopy", "-O", "binary", "poll.elf", "image.bin")
    audit(work, "poll.elf")
    raw = (work / "image.bin").read_bytes()
    verify(raw, image()[:TEXT])
    return raw.ljust(SIZE, b"\0")
