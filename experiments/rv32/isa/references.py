"""Check the physical PicoRV32 bus and the RV32I effects of two external models."""

from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import re
import shutil
import struct
import subprocess

from ..__main__ import PICO, check_bytes, digest, read_ram, run, sail_config
from ..contract import BASE, SIZE, Commit, compare
from ..traces import pico_trace, sail_trace

TB = Path(__file__).with_name("pico_tb.sv")


def sail_commits(trace: str) -> list[Commit]:
    """R0 validates the record grammar. Preserve widths before padding narrow data."""
    masks = []

    def pad(match):
        prefix, address, bits = match.groups()
        size = len(bits) // 2
        offset = int(address, 16) % 4
        if offset % size:
            raise ValueError(f"misaligned Sail transfer: {match[0]}")
        masks.append(((1 << size) - 1) << offset)
        return f"{prefix}{int(bits, 16) << (8 * offset):08X}"

    pattern = r"^(mem\[[RW],(0x\w+)\] (?:->|<-) 0x)([\da-fA-F]{2}|[\da-fA-F]{4}|[\da-fA-F]{8})$"
    rows = sail_trace(re.sub(pattern, pad, trace, flags=re.M))
    active = iter(masks)
    for i, row in enumerate(rows):
        if row.memory:
            op, addr, _, data = row.memory
            rows[i] = replace(row, memory=(op, addr, next(active), data))
    return rows


def pico_commits(trace: str, image: bytes) -> tuple[list[Commit], int]:
    """Pico reads full words. Reconstruct effective addresses from its own GPR writes."""
    rows, bus, cycles = pico_trace(trace)
    # The fixed non-pipelined monitor logs one BUS immediately before the
    # corresponding RET. Compare their ordering as well as their payloads.
    tags = [line.split()[0] for line in trace.splitlines() if line.startswith(("RET ", "BUS "))]
    expected = [tag for row in rows for tag in (("BUS", "RET") if row.memory else ("RET",))]
    if tags != expected or bus != [row.memory for row in rows if row.memory]:
        raise ValueError("PicoRV32 data handshakes differ from RVFI")
    regs = [0] * 32
    ram = bytearray(image)
    for i, row in enumerate(rows):
        if row.memory:
            op, address, mask, data = row.memory
            insn = row.insn
            write = op == "W"
            if insn & 127 != (35 if write else 3):
                raise ValueError(f"unexpected transfer at commit {i}")
            imm = insn >> 20
            if write:
                imm = (imm & ~31) | (insn >> 7 & 31)
            addr = (regs[insn >> 15 & 31] + ((imm ^ 2048) - 2048)) & 0xFFFFFFFF
            lane = addr % 4
            size = 1 << (insn >> 12 & 3)
            active = ((1 << size) - 1) << lane
            if (address != addr - lane or not BASE <= address < BASE + SIZE or
                    size > 4 or addr % size or mask != (active if write else 15)):
                raise ValueError(f"bad PicoRV32 word address or strobes at commit {i}: {row.memory}")
            offset = addr - BASE
            if write:
                ram[offset:offset+size] = data.to_bytes(4, "little")[lane:lane+size]
            elif data != struct.unpack_from("<I", ram, address-BASE)[0]:
                raise ValueError(f"wrong PicoRV32 read word at commit {i}")
            payload = data & (((1 << (8 * size)) - 1) << (8 * lane))
            rows[i] = replace(row, memory=(op, addr, active, payload))
        if row.write:
            rd, value = row.write
            regs[rd] = value
    return rows, cycles


def versions(work: Path) -> dict:
    tools = {}
    for tool, version in (("iverilog", "12.0"), ("vvp", "12.0"),
                          ("sail_riscv_sim", "0.17.1"), ("llvm-objcopy", "21.1.8")):
        flag = "-V" if tool in ("iverilog", "vvp") else "--version"
        result = subprocess.run([tool, flag], cwd=work, capture_output=True, text=True,
                                check=True, timeout=20)
        lines = (result.stdout + result.stderr).splitlines()
        pattern = rf"(?<![\d.]){re.escape(version)}(?![\d.])"
        line = next((s for s in lines if re.search(pattern, s)), None)
        if not line:
            raise ValueError(f"{tool} requires {version}, got {lines[:2]}")
        tools[tool] = line
    return tools


def check(work: Path, elf: Path, image: bytes, commits: list[Commit],
          final: bytes, pico: Path) -> dict:
    work, elf, pico = work.resolve(), elf.resolve(), pico.resolve()
    if not commits or commits[-1].memory != ("W", BASE+0xF00, 15, 1):
        raise ValueError("expected an exit store")
    stop = commits[-1].next_pc
    sail = shutil.which("sail_riscv_sim")
    if not sail:
        raise FileNotFoundError("sail_riscv_sim")
    files = (pico / "picorv32.v", pico / "COPYING", TB, Path(sail))
    hashes = {path.name: digest(path) for path in files}
    tools = versions(work)
    run(work, "llvm-objcopy", "-O", "binary", elf, "loaded.bin")
    loaded = (work / "loaded.bin").read_bytes().ljust(SIZE, b"\0")
    hashes["image"] = check_bytes("ELF load image", image, loaded)
    hashes["elf"] = digest(elf)
    isa = sail_config(work)
    hashes["sail.json"] = digest(work / "sail.json")
    run(work, sail, "--config", "sail.json", "--inst-limit", str(len(commits)+1),
        "--dump-memory", "sail", "--trace-instr", "--trace-gpr", "--trace-mem",
        "--trace-output", "sail.trace", elf)
    witness = sail_commits((work / "sail.trace").read_text())
    compare(commits, witness[:-1])
    if (witness[-1].order, witness[-1].pc, witness[-1].insn) != (len(commits), stop, 0x6F):
        raise ValueError(f"wrong Sail stop witness: {witness[-1]}")
    hashes["sail.trace"] = digest(work / "sail.trace")
    hashes["sail.ram"] = check_bytes("Sail", final, (work / "sail.0x80000000.bin").read_bytes())

    words = struct.unpack("<1024I", image)
    (work / "initial.hex").write_text("".join(f"{word:08x}\n" for word in words))
    run(work, "iverilog", "-g2012", "-DRISCV_FORMAL", "-s", "pico_tb", "-o",
        "pico", pico / "picorv32.v", TB)
    runs = []
    for wait in (0, 2):
        trace = run(work, "vvp", "pico", f"+wait={wait}", f"+stop={stop:x}")
        # Drop Icarus' absolute path in the $finish footer.
        clean = "".join(line for line in trace.splitlines(True) if "$finish called at" not in line)
        (work / f"pico-{wait}.trace").write_text(clean)
        hashes[f"pico-{wait}.trace"] = sha256(clean.encode()).hexdigest()
        observed, cycles = pico_commits(trace, image)
        compare(commits, observed)
        hashes[f"pico-{wait}.ram"] = check_bytes("PicoRV32", final, read_ram(work))
        (work / "final.hex").rename(work / f"pico-{wait}.hex")
        runs.append(dict(ready_every=wait+1, cycles=cycles))
    return dict(commits=len(commits), accesses=sum(c.memory is not None for c in commits),
                pico_revision=PICO, pico=runs, sail_isa=isa, tools=tools, sha256=hashes)
