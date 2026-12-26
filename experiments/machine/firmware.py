"""Build and audit the R6a.1 RV32I/Zicsr trap image and its RAM signature."""

from hashlib import sha256
from pathlib import Path
import re
import shutil
from struct import pack

from ..rv32.__main__ import run
from ..rv32.contract import BASE

HERE = Path(__file__).resolve().parent
EXIT = BASE + 0x400
HANDLER = BASE + 0x200
STOP = BASE + 0x140


def _page(io_base):
    if io_base not in (0x1000, 0x2000):
        raise ValueError("expected IO base 0x1000 or 0x2000")
    return io_base >> 12


def events(io_base=0x1000):
    """Reviewed (fault PC, cause, mtval, resume PC) in execution order."""
    _page(io_base)
    return [
        (BASE+0x088,  2, 0xFFFFFFFF,     BASE+0x08C),  # illegal encoding
        (BASE+0x08C,  2, 0x7C002AF3,     BASE+0x090),  # unimplemented CSR
        (BASE+0x090,  2, 0xF14C2AF3,     BASE+0x094),  # rs1 != x0 with value 0
        (BASE+0x094,  2, 0xF1401073,     BASE+0x098),  # write to read-only CSR
        (BASE+0x098, 11, 0,              BASE+0x09C),  # ECALL
        (BASE+0x09C,  3, BASE+0x09C,     BASE+0x0A0),  # EBREAK
        (BASE+0x0A8,  0, BASE+0x0AA,     BASE+0x0AC),  # JAL
        (BASE+0x0AC,  0, EXIT+2,         BASE+0x0B0),  # JALR clears bit 0
        (BASE+0x0B0,  4, EXIT+1,         BASE+0x0B4),
        (BASE+0x0B4,  6, EXIT+2,         BASE+0x0B8),
        (BASE+0x0C0,  5, 0x40000003,     BASE+0x0C4),  # AXI DECERR
        (BASE+0x0C4,  7, 0x40000002,     BASE+0x0C8),
        (BASE+0x0C8,  5, io_base+0x300,  BASE+0x0CC),  # APB SLVERR
        (BASE+0x0CC,  7, io_base+0x24,   BASE+0x0D0),
        (0x40000000,  1, 0x40000000,     BASE+0x0E0),  # failed fetch resumes at ra
        (BASE+0x108,  5, io_base+4,      BASE+0x10C),  # local narrow-read guard
    ]


def ram(io_base=0x1000):
    """EXIT, the handler's sixteen rows, and all untouched bytes."""
    log = b"".join(pack("<4I", pc, cause, value, 0x1880)
                   for pc, cause, value, _ in events(io_base))
    return (pack("<I", 1) + log).ljust(1024, b"\0")


# Reviewed instruction words. The second image changes only the first LUI.
MAIN = (
    0x00001437, 0x800004B7, 0x20348293, 0x30529073,
    0x40048493, 0x00448913, 0x00200993, 0x00100A13,
    0x35A00A93, 0x35A00B13, 0x40000BB7, 0x00000C13,
    0x30046073, 0x3407D2F3, 0x10029263, 0x3401F2F3,
    0x00F00313, 0x0E629C63, 0x3400E2F3, 0x00C00313,
    0x0E629663, 0x340B12F3, 0x00D00313, 0x0E629063,
    0x340A22F3, 0x0D629C63, 0x340A32F3, 0x001B0313,
    0x0C629663, 0x340022F3, 0x0D629263, 0xF14072F3,
    0x0A029E63, 0x00300993, 0xFFFFFFFF, 0x7C002AF3,
    0xF14C2AF3, 0xF1401073, 0x00000073, 0x00100073,
    0x096A9E63, 0x00400993, 0x00200AEF, 0x00348AE7,
    0x0014AA83, 0x0164A123, 0x096A9263, 0x00500993,
    0x003B8A83, 0x016B9123, 0x30042A83, 0x03640223,
    0x02442283, 0x06029463, 0x076A9263, 0x000B80E7,
    0x00600993, 0x04100293, 0x00540023, 0x01000393,
    0x00842283, 0x0022F293, 0x00029863, 0xFFF38393,
    0xFE0398E3, 0x0380006F, 0x00440A83, 0x00442283,
    0x05A00313, 0x02629463, 0x036A9263, 0x00700993,
    0x10448293, 0x00591C63, 0x300022F3, 0x00002337,
    0x88830313, 0x00629463, 0x00100993, 0x0134A023,
    0x0000006F,
)
ROUTINE = (
    0x341022F3, 0x34202373, 0x343023F3, 0x30002E73,
    0x00592023, 0x00692223, 0x00792423, 0x01C92623,
    0x01090913, 0x00728293, 0x01431463, 0x00008293,
    0x34129073, 0x30200073,
)


def expected(io_base=0x1000):
    words = MAIN if _page(io_base) == 1 else (0x00002437, *MAIN[1:])
    code = b"".join(pack("<I", word) for word in words)
    return code.ljust(HANDLER - BASE, b"\0") + b"".join(pack("<I", word) for word in ROUTINE)


def verify(image, reference):
    if len(image) != len(reference) or len(image) > EXIT - BASE:
        raise ValueError(f"unexpected trap firmware length {len(image)}")
    for offset in range(0, len(reference), 4):
        want, got = reference[offset:offset+4], image[offset:offset+4]
        if got != want:
            raise ValueError(f"trap firmware PC {BASE + offset:#x}: "
                             f"expected bytes {want.hex()}, got {got.hex()}")


def _audit(work, size):
    info = run(work, "llvm-readelf", "-h", "-SW", "-A", "traps.elf")
    if not re.search(rf"Entry point address:\s+{BASE:#x}$", info, re.M):
        raise ValueError("ELF entry does not match the reset PC")
    if not re.search(r"Value: rv32i2p1_zicsr2p0$", info, re.M):
        raise ValueError("expected exactly RV32I 2.1 and Zicsr 2.0")
    executable = re.findall(r"\]\s+(\S+)\s+\S+\s+([0-9a-f]+)\s+\S+\s+([0-9a-f]+)"
                            r"\s+\S+\s+\w*X", info)
    if len(executable) != 1 or executable[0][:2] != (".text", f"{BASE:x}") or int(executable[0][2], 16) != size:
        raise ValueError(f"unexpected executable sections {executable}")
    if run(work, "llvm-nm", "--undefined-only", "traps.elf").strip():
        raise ValueError("unresolved firmware symbols")
    symbols = run(work, "llvm-nm", "--extern-only", "traps.elf")
    for name, address in (("_start", BASE), ("stop", STOP), ("handler", HANDLER)):
        if not re.search(rf"^{address:x} T {name}$", symbols, re.M):
            raise ValueError(f"expected {name} at {address:#x}")


def build(work: Path, io_base=0x1000, *, linker=None):
    """Assemble and link in a caller-owned directory. Validate the ELF and every byte."""
    page = _page(io_base)
    work.mkdir(parents=True, exist_ok=True)
    linker = linker or ("ld.lld-21" if shutil.which("ld.lld-21") else "ld.lld")
    run(work, "clang", "--target=riscv32-unknown-elf", "-march=rv32i_zicsr", "-mabi=ilp32",
        "-mno-relax", f"-DIO_PAGE={page}", "-c", HERE / "traps.S", "-o", "traps.o")
    run(work, linker, "-m", "elf32lriscv", "--no-relax", "-T", HERE / "link.ld",
        "traps.o", "-o", "traps.elf")
    run(work, "llvm-objcopy", "-O", "binary", "traps.elf", "image.bin")
    image = (work / "image.bin").read_bytes()
    verify(image, expected(io_base))
    _audit(work, len(image))
    tools = [run(work, tool, "--version").splitlines()[0]
             for tool in ("clang", linker, "llvm-objcopy")]
    sources = {name: sha256((HERE / name).read_bytes()).hexdigest() for name in ("traps.S", "link.ld")}
    return image, dict(io_base=io_base, entry=BASE, handler=HANDLER, exit_addr=EXIT, tools=tools,
                       sources=sources, elf_sha256=sha256((work / "traps.elf").read_bytes()).hexdigest(),
                       image_bytes=len(image), image_sha256=sha256(image).hexdigest())
