"""Link and audit the R3 test programs using only freestanding RV32I objects."""

from pathlib import Path
import re

from ..__main__ import run
from ..contract import BASE, SIZE

HERE = Path(__file__).resolve().parent
FLAGS = ("--target=riscv32-unknown-elf", "-march=rv32i", "-mabi=ilp32", "-mno-relax")
C_FLAGS = ("-ffreestanding", "-nostdinc", "-fno-stack-protector", "-fno-unwind-tables",
           "-O2", "-fno-unroll-loops")
# Only normal retirements are allowed in the successful firmware images.
ALLOWED = frozenset("""
    lui auipc jal jalr beq bne blt bge bltu bgeu
    lb lh lw lbu lhu sb sh sw fence
    addi slti sltiu xori ori andi slli srli srai
    add sub sll slt sltu xor srl sra or and
""".split())


def audit(work: Path, elf: str) -> None:
    info = run(work, "llvm-readelf", "-SW", "-A", elf)
    if not re.search(r"Value: rv32i2p1$", info, re.M):
        raise ValueError("expected exactly RV32I 2.1")
    executable = re.findall(r"\]\s+(\S+)\s+\S+\s+([0-9a-f]+)\s+\S+\s+([0-9a-f]+)"
                            r"\s+\S+\s+\w*X", info)
    if len(executable) != 1 or executable[0][:2] != (".text", f"{BASE:x}"):
        raise ValueError(f"unexpected executable sections {executable}")
    if run(work, "llvm-nm", "--undefined-only", elf).strip():
        raise ValueError("unresolved firmware symbols")
    symbols = run(work, "llvm-nm", "--extern-only", elf)
    if (not re.search(rf"^{BASE:x} T _start$", symbols, re.M) or
            not re.search(r"^[0-9a-f]+ T stop$", symbols, re.M)):
        raise ValueError("expected entry at reset PC and global stop label")

    listing = run(work, "llvm-objdump", "-d", "--disassemble-zeroes", "-M",
                  "no-aliases,numeric", elf)
    (work / "disasm.txt").write_text(listing)
    image = (work / "image.bin").read_bytes()
    if not 0 < len(image) <= SIZE:
        raise ValueError(f"bad image size: {len(image)}")
    offset = 0
    for addr, word, op in re.findall(r"^([0-9a-f]+):\s+([0-9a-f]{8})\s+(\S+)", listing, re.M):
        if (int(addr, 16) != BASE + offset or op not in ALLOWED or
                int(word, 16).to_bytes(4, "little") != image[offset:offset+4]):
            raise ValueError(f"unexpected RV32I instruction at {addr}: {word} {op}")
        offset += 4
    if not offset or offset != int(executable[0][2], 16):
        raise ValueError(f"incomplete disassembly: checked {offset} bytes")


def _link(work, name, files, linker):
    objects = []
    for file in files:
        args = C_FLAGS if file.endswith(".c") else ()
        obj = Path(file).stem + ".o"
        run(work, "clang", *FLAGS, *args, "-c", file, "-o", obj)
        objects.append(obj)
    # Invoke the linker directly with this explicit object list, no startup
    # objects, system libraries or compiler runtime supplied by a driver.
    elf = name + ".elf"
    run(work, linker, "-m", "elf32lriscv", "--no-relax", "-T", HERE / "link.ld",
        *objects, "-o", elf)
    run(work, "llvm-objcopy", "-O", "binary", elf, "image.bin")
    audit(work, elf)
    return work / elf


def build(work: Path, name: str, linker="ld.lld-21") -> Path:
    files = {"coverage": ("coverage.S",), "kernel": ("start.S", "kernel.c")}[name]
    for file in files:
        (work / file).write_bytes((HERE / file).read_bytes())
    return _link(work, name, files, linker)


def assemble(work: Path, source: str, linker="ld.lld-21") -> Path:
    (work / "random.S").write_text(source)
    return _link(work, "random", ("random.S",), linker)
