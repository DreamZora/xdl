"""Build the R4c freestanding RV32I poller and verify the executable bytes."""
from hashlib import sha256
from pathlib import Path
import shutil

from ..rv32.__main__ import run
from ..rv32.contract import BASE
from ..rv32.isa.build import FLAGS, audit

HERE = Path(__file__).resolve().parent
EXIT = 0x80000400
# Reviewed machine words, grouped by the software-visible operation. The
# first LUI alone changes when the peripheral page moves. Keep tests usable
# without the cross tools and localize code drift by PC when linking.
COMMON = (
    0x00001437, 0x800004B7, 0x40048493, 0x00200913, 0x32100293,  # bases and signature
    0x0054A223, 0x0044A303, 0x00628663, 0x0124A023, 0x0000006F,
    0x00300913, 0x01000393, 0x00842283, 0x0012F313, 0x00031863,  # TX
    0xFFF38393, 0xFE0398E3, 0xFDDFF06F, 0x04100293, 0x00540023,
    0x00400913, 0x01000393, 0x00842283, 0x0022F313, 0x00031863,  # RX
    0xFFF38393, 0xFE0398E3, 0xFB5FF06F, 0x00442283, 0x05A00313, 0xFA6294E3,
    0x00500913, 0x12300293, 0x00542823, 0x006408A3, 0x01442283,  # GPIO and PWM
    0x03500313, 0xF86296E3, 0x00300293, 0x02542223, 0x00100993, 0x03342023,
    0x00600913, 0x04000293, 0x02542A23, 0x03342823, 0x01000393,  # timer
    0x03C42283, 0x0012F313, 0x00031863, 0xFFF38393, 0xFE0398E3, 0xF51FF06F,
    0x03842283, 0xFC02F313, 0xF40312E3, 0x02042823, 0x03342E23,
    0x01000393, 0x03C42283, 0x0012F313, 0x00030863, 0xFFF38393, 0xFE0398E3, 0xF21FF06F,
)
EXTRA = (
    0x00700913, 0x0A600293, 0x04542023, 0x01000393, 0x04442283,  # SPI
    0x0012F313, 0x00031863, 0xFFF38393, 0xFE0398E3, 0xEF9FF06F,
    0x04842283, 0x03C00313, 0xEE6296E3,
    0x00800913, 0x0A500293, 0x04542823, 0x01000393, 0x05442283,  # I2C
    0x0012F313, 0x00031863, 0xFFF38393, 0xFE0398E3, 0xEC5FF06F,
    0x0022F313, 0xEA031EE3,
    0x10000293, 0x06542023, 0x05A00293, 0x06542223, 0x06042023,  # watchdog
)
FINISH = (0x0134A023, 0x0000006F)


def expected(full, io_base=0x1000):
    if io_base not in (0x1000, 0x2000):
        raise ValueError("expected IO base 0x1000 or 0x2000")
    start = COMMON if io_base == 0x1000 else (0x00002437, *COMMON[1:])
    words = start + (EXTRA if full else ()) + FINISH
    return b"".join(word.to_bytes(4, "little") for word in words)


def verify(image, reference):
    if len(image) != len(reference) or len(image) > EXIT - BASE:
        raise ValueError(f"unexpected poll firmware length {len(image)}")
    for offset in range(0, len(reference), 4):
        want, got = reference[offset:offset+4], image[offset:offset+4]
        if got != want:
            raise ValueError(f"poll firmware PC {BASE + offset:#x}: "
                             f"expected bytes {want.hex()}, got {got.hex()}")


def build(work: Path, full: bool, io_base: int = 0x1000, *, linker=None):
    """Place poll.elf and its unpadded image.bin in the requested work directory."""
    reference = expected(full, io_base)
    work.mkdir(parents=True, exist_ok=True)
    linker = linker or ("ld.lld-21" if shutil.which("ld.lld-21") else "ld.lld")
    run(work, "clang", *FLAGS, f"-DIO_PAGE={io_base >> 12}", f"-DFULL={int(full)}",
        "-c", HERE / "poll.S", "-o", "poll.o")
    run(work, linker, "-m", "elf32lriscv", "--no-relax", "-T", HERE / "link.ld",
        "poll.o", "-o", "poll.elf")
    run(work, "llvm-objcopy", "-O", "binary", "poll.elf", "image.bin")
    audit(work, "poll.elf")
    image = (work / "image.bin").read_bytes()
    verify(image, reference)
    tools = [run(work, tool, "--version").splitlines()[0]
             for tool in ("clang", linker, "llvm-objcopy")]
    sources = {name: sha256((HERE / name).read_bytes()).hexdigest() for name in ("poll.S", "link.ld")}
    return image, dict(full=full, io_base=io_base, entry=BASE, exit_addr=EXIT, tools=tools,
                       sources=sources, elf_sha256=sha256((work / "poll.elf").read_bytes()).hexdigest(),
                       image_bytes=len(image), image_sha256=sha256(image).hexdigest())
