"""R6c.4 shared-memory fixture for both RV32 cores. Addresses are absolute."""
from hashlib import sha256
from pathlib import Path
import re
from struct import pack

HERE = Path(__file__).resolve().parent

PINS = {
    "quiet": "104d25aed1084b7fe5e0a12828a4f97c4f55c02b711a701568638186fb612370",
    "race": "efeb000f27175db244437f73218be727b1f7d14d99b5e3358c23164af0c43bd4",
    "retry": "16121e18a7423700091b8b4a444d32b16d069299ce1174562bd22520de24324e",
}
PROFILES = tuple(PINS)
BASE = 0x80000000
FINISH = BASE + 0x180
STOP = BASE + 0x184
HANDLER = BASE + 0x200
SIZE = 1024
CONTROL = 0x2000
DATA = 0x80004000
SRC = DATA + 0x40
DST = DATA + 0x200
LENGTH = 253
IRQ_COUNT = DATA + 0x3f0
ERROR_COUNT = DATA + 0x3f4
SCRATCH = DATA + 0x3f8
EXIT = DATA + 0x3fc
GUARD = 0x3cc3a55a


def data() -> bytes:
    """One KiB of RAM. Every copied byte changes and all source bytes differ."""
    words = [GUARD] * (SIZE // 4)
    start = (SRC - DATA) // 4
    words[start:start+64] = [0xc0804000 + i * 0x01010101 for i in range(64)]
    words[-4:] = [0] * 4
    return pack("<256I", *words)


def image(profile: str) -> bytes:
    """Read a frozen Xumi hex image without requiring the compiler toolchain."""
    if profile not in PROFILES:
        raise ValueError(f"unknown DMA firmware profile {profile!r}")
    text = (HERE / f"{profile}.hex").read_text(encoding="ascii")
    if not re.fullmatch(r"(?:[0-9a-f]{8}\n){256}", text):
        raise ValueError(f"{profile} needs 256 32-bit ROM words")
    rom = pack("<256I", *(int(line, 16) for line in text.splitlines()))
    if sha256(rom).hexdigest() != PINS[profile]:
        raise ValueError(f"{profile} ROM digest mismatch")
    return rom


def _verify(profile: str, raw: bytes) -> bytes:
    """Reject truncation, overflow and differences at any PC, including padding."""
    reference = image(profile)
    size = 632 if profile == "retry" else 604
    if len(raw) != size or len(raw) > SIZE:
        raise ValueError(f"{profile} text needs {size} bytes, got {len(raw)}")
    rom = raw.ljust(SIZE, b"\0")
    for offset in range(0, SIZE, 4):
        want, got = reference[offset:offset+4], rom[offset:offset+4]
        if want != got:
            raise ValueError(f"{profile} PC {BASE+offset:#x}: expected bytes {want.hex()}, got {got.hex()}")
    return rom


def build(work: Path, profile: str) -> bytes:
    """Rebuild one linked RV32 image and compare it with every frozen word."""
    from ...rv32.__main__ import run

    if profile not in PROFILES:
        raise ValueError(f"unknown DMA firmware profile {profile!r}")
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    obj, elf, binary = (f"{profile}.{suffix}" for suffix in ("o", "elf", "bin"))
    run(work, "clang", "--target=riscv32-unknown-elf", "-march=rv32i_zicsr", "-mabi=ilp32",
        "-mno-relax", f"-DRACE={int(profile == 'race')}", f"-DRETRY={int(profile == 'retry')}",
        "-c", HERE / "copy.S", "-o", obj)
    run(work, "ld.lld-21", "-m", "elf32lriscv", "--no-relax", "-T", HERE / "link.ld",
        obj, "-o", elf)
    info = run(work, "llvm-readelf", "-h", "-A", elf)
    if not re.search(rf"Entry point address:\s+{BASE:#x}$", info, re.M):
        raise ValueError(f"{profile} ELF entry does not match the reset PC")
    if not re.search(r"Value: rv32i2p1_zicsr2p0$", info, re.M):
        raise ValueError(f"{profile} needs RV32I 2.1 and Zicsr 2.0")
    if run(work, "llvm-nm", "--undefined-only", elf).strip():
        raise ValueError(f"{profile} contains undefined references")
    run(work, "llvm-objcopy", "-O", "binary", elf, binary)
    return _verify(profile, (work / binary).read_bytes())
