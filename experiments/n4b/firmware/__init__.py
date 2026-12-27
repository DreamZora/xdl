"""Frozen firmware and reproducible LLVM build for the R6c CPU in N4b."""
from hashlib import sha256
from pathlib import Path
from struct import pack

from ...r6c import firmware as r6c

HERE = Path(__file__).resolve().parent
BASE, FINISH, STOP, HANDLER = r6c.BASE, r6c.FINISH, r6c.STOP, r6c.HANDLER
RAM = EXIT = 0x80004000
UART = 0x1000
CONTROL = 0x2000
WORK = 0x700
TEXT = 588
SIZE = 1024
PINS = {
    "poll": "aed53c563f46f9ee58a44e319feb0fe7a29f6b7afbf6865908877552a25f7774",
    "irq": "d45fafa8530c8e45771f2b9b44e565f91171b5549037f60e57d3242a368244e9",
    "poll_retry": "4e47b932e75f366d9be50c4f965de30e2c8795595e7eee06430a93b82da96280",
    "irq_retry": "b0e055c8fe5a20210c1f3c253e7a6606da4db9961a3902e525fcee047ba63260",
}
PROFILES = tuple(PINS)


def image(profile: str) -> bytes:
    if profile not in PROFILES:
        raise ValueError(f"unknown N4b firmware {profile!r}")
    words = (HERE / f"{profile}.hex").read_text(encoding="ascii").splitlines()
    if len(words) != 256 or any(len(word) != 8 for word in words):
        raise ValueError("expected one 32-bit word at each of 256 addresses")
    rom = pack("<256I", *(int(word, 16) for word in words))
    if sha256(rom).hexdigest() != PINS[profile]:
        raise ValueError(f"{profile} ROM digest mismatch")
    return rom


def build(work: Path, profile: str, linker="ld.lld-21") -> bytes:
    """Share the R6c linker layout, including trap vector and exit instructions."""
    from ...mcu.firmware import verify
    from ...rv32.__main__ import run

    frozen = image(profile)
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    obj, elf, raw = (f"{profile}.{suffix}" for suffix in ("o", "elf", "bin"))
    run(work, "clang", "--target=riscv32-unknown-elf", "-march=rv32i_zicsr", "-mabi=ilp32",
        "-mno-relax", f"-DIRQ={int(profile.startswith('irq'))}",
        f"-DRETRY={int(profile.endswith('_retry'))}", "-c", HERE / "control.S", "-o", obj)
    run(work, linker, "-m", "elf32lriscv", "--no-relax", "-T", r6c.HERE / "link.ld",
        obj, "-o", elf)
    if "Value: rv32i2p1_zicsr2p0\n" not in run(work, "llvm-readelf", "-A", elf):
        raise ValueError(f"{profile} needs RV32I 2.1 and Zicsr 2.0")
    if run(work, "llvm-nm", "--undefined-only", elf).strip():
        raise ValueError(f"{profile} contains unresolved symbols")
    run(work, "llvm-objcopy", "-O", "binary", elf, raw)
    text = (work / raw).read_bytes()
    verify(text, frozen[:TEXT])
    return text.ljust(SIZE, b"\0")
