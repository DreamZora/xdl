"""Build and audit paired polling and interrupt-driven firmware for R6a.2."""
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
RESUME = BASE + 0x100
STOP = BASE + 0x124
EVENTS = ((11, 1), (11, 2), (11, 2), (3, 0), (7, 0))


def ram():
    """EXIT, five pairs of (cause code, claimed ID or 0), UART RX and guard bytes."""
    services = b"".join(pack("<II", *event) for event in EVENTS)
    return (pack("<I", 1) + services + pack("<I", 0x5a)).ljust(1024, b"\0")


def _page(io_base):
    if io_base not in (0x1000, 0x2000):
        raise ValueError("expected IO base 0x1000 or 0x2000")
    return io_base >> 12


# Reviewed words. The two ELFs share setup and exit code. Relocating the
# peripheral page changes only the very first LUI.
START = (
    0x00001437, 0x800004B7, 0x20048293, 0x30529073,
    0x40048493, 0x00448913, 0x00200993, 0x01C48A13,
    0x02C48A93, 0x00001B37, 0x888B0B13, 0x80000BB7,
    0x304B1073, 0x304022F3, 0x0F629463, 0x00300C13,
    0x07842823, 0x00100293, 0x08542823, 0xFFF00293,
    0x08542423, 0x08042623, 0x08000293, 0x08542423,
    0x04100293, 0x00542023, 0x01000393, 0x07442283,
    0x01829663, 0x34402373, 0x01630863, 0xFFF38393,
    0xFE0396E3, 0x09C0006F, 0x00300993, 0x0700006F,
)
END = (
    0x03591063, 0x344022F3, 0x00029C63, 0x07C42283,
    0x00029863, 0x07442283, 0x00029463, 0x00100993,
    0x0134A023, 0x0000006F,
)
IRQ = (
    0x342022F3, 0xF002DEE3, 0x0172C2B3, 0x34102373,
    0x100B8393, 0xF07316E3, 0x34302373, 0xF00312E3,
    0xF15970E3, 0x00000313, 0x05497263, 0x00B00393,
    0xEE7298E3, 0x07842303, 0x00448393, 0x02791063,
    0x00100393, 0xEC731EE3, 0x00442E03, 0x05A00393,
    0xEC7E18E3, 0x03C4A623, 0x00C0006F, 0x00200393,
    0xEC7310E3, 0x06642C23, 0x0300006F, 0x01491A63,
    0x00300393, 0xEA7296E3, 0x08042823, 0x01C0006F,
    0x00700393, 0xE8729EE3, 0xFFF00393, 0x08742423,
    0x08742623, 0x08742423, 0x00592023, 0x00692223,
    0x00890913, 0x30200073,
)
POLL = (
    0x34402373, 0x00B35393, 0x00B00293, 0x00039E63,
    0x00837393, 0x00300293, 0x00039863, 0x08037393,
    0x00700293, 0xEE038EE3, 0xEF597CE3, 0x00000313,
    0x05497263, 0x00B00393, 0xEE7294E3, 0x07842303,
    0x00448393, 0x02791063, 0x00100393, 0xEC731AE3,
    0x00442E03, 0x05A00393, 0xEC7E14E3, 0x03C4A623,
    0x00C0006F, 0x00200393, 0xEA731CE3, 0x06642C23,
    0x0300006F, 0x01491A63, 0x00300393, 0xEA7292E3,
    0x08042823, 0x01C0006F, 0x00700393, 0xE8729AE3,
    0xFFF00393, 0x08742423, 0x08742623, 0x08742423,
    0x00592023, 0x00692223, 0x00890913, 0x01590463,
    0xF51FF06F, 0xE4DFF06F,
)


def expected(io_base=0x1000, *, polling=False):
    start = START if _page(io_base) == 1 else (0x00002437, *START[1:])
    dispatch = 0x1040006F if polling else 0x30046073

    def code(words):
        return b"".join(pack("<I", word) for word in words)

    main = code(start).ljust(0xfc, b"\0") + code((dispatch, *END))
    return main.ljust(HANDLER - BASE, b"\0") + code(POLL if polling else IRQ)


def verify(image, reference):
    if len(image) != len(reference) or len(image) > EXIT - BASE:
        raise ValueError(f"unexpected device firmware length {len(image)}")
    for offset in range(0, len(reference), 4):
        want, got = reference[offset:offset+4], image[offset:offset+4]
        if got != want:
            raise ValueError(f"device firmware PC {BASE + offset:#x}: "
                             f"expected bytes {want.hex()}, got {got.hex()}")


def _audit(work, size):
    info = run(work, "llvm-readelf", "-h", "-SW", "-A", "devices.elf")
    if not re.search(rf"Entry point address:\s+{BASE:#x}$", info, re.M):
        raise ValueError("ELF entry does not match the reset PC")
    if not re.search(r"Value: rv32i2p1_zicsr2p0$", info, re.M):
        raise ValueError("expected exactly RV32I 2.1 and Zicsr 2.0")
    executable = re.findall(r"\]\s+(\S+)\s+\S+\s+([0-9a-f]+)\s+\S+\s+([0-9a-f]+)"
                            r"\s+\S+\s+\w*X", info)
    if len(executable) != 1 or executable[0][:2] != (".text", f"{BASE:x}") or int(executable[0][2], 16) != size:
        raise ValueError(f"unexpected executable sections {executable}")
    if run(work, "llvm-nm", "--undefined-only", "devices.elf").strip():
        raise ValueError("unresolved firmware symbols")
    symbols = run(work, "llvm-nm", "--extern-only", "devices.elf")
    for name, address in (("_start", BASE), ("stop", STOP), ("handler", HANDLER), ("resume", RESUME)):
        if not re.search(rf"^{address:x} T {name}$", symbols, re.M):
            raise ValueError(f"expected {name} at {address:#x}")


def build(work: Path, io_base=0x1000, *, polling=False, linker=None):
    """Assemble and link in a caller-owned directory. Validate the ELF and every byte."""
    page = _page(io_base)
    work.mkdir(parents=True, exist_ok=True)
    linker = linker or ("ld.lld-21" if shutil.which("ld.lld-21") else "ld.lld")
    run(work, "clang", "--target=riscv32-unknown-elf", "-march=rv32i_zicsr", "-mabi=ilp32",
        "-mno-relax", f"-DIO_PAGE={page}", f"-DPOLLING={int(polling)}",
        "-c", HERE / "devices.S", "-o", "devices.o")
    run(work, linker, "-m", "elf32lriscv", "--no-relax", "-T", HERE / "link.ld",
        "devices.o", "-o", "devices.elf")
    run(work, "llvm-objcopy", "-O", "binary", "devices.elf", "image.bin")
    image = (work / "image.bin").read_bytes()
    verify(image, expected(io_base, polling=polling))
    _audit(work, len(image))
    tools = [run(work, tool, "--version").splitlines()[0]
             for tool in ("clang", linker, "llvm-objcopy")]
    sources = {name: sha256((HERE / name).read_bytes()).hexdigest() for name in ("devices.S", "link.ld")}
    return image, dict(io_base=io_base, polling=polling, entry=BASE, handler=HANDLER,
                       exit_addr=EXIT, tools=tools,
                       sources=sources, elf_sha256=sha256((work / "devices.elf").read_bytes()).hexdigest(),
                       image_bytes=len(image), image_sha256=sha256(image).hexdigest())
