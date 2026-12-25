"""Build one ELF and check the fixed Sail and PicoRV32 reference environment."""

import argparse
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile

from .contract import BASE, FINAL, INITIAL, SIZE, STOP, WORDS, Divergence, compare, expected, inject
from .traces import pico_trace, sail_trace

HERE = Path(__file__).resolve().parent
PICO = "ef203c2b0a3fb793280f5114941416c425c5b461"
PINS = {
    "picorv32.v": "0836050971b3c6cdd28ac3b1e5719a67fb645161912bef1e472e63995ceb0622",
    "COPYING": "041ebc727233e5bf096dd41260cbb81014d3d29ca007a15f3b1807d4e9ff288e",
    "sum.elf": "da1277f6977be400d101efff599c5bd8f4254dbccedb17d7bc593cd19aaa2f70",
    "sail_riscv_sim": "9e4fc4527c8e77b23d85f0608f7511e52cbdfb33de879733b6dd984e479b5da9",
}


def digest(file: Path) -> str:
    result = sha256(file.read_bytes()).hexdigest()
    if file.name in PINS and result != PINS[file.name]:
        raise ValueError(f"{file.name} SHA-256 expected {PINS[file.name]}, got {result}")
    return result


def run(work: Path, *cmd) -> str:
    proc = subprocess.run(cmd, cwd=work, capture_output=True, text=True, timeout=20)
    if proc.returncode:
        raise RuntimeError(f"{cmd} exited {proc.returncode}\n{proc.stdout}\n{proc.stderr}")
    return proc.stdout


def sail_config(work: Path) -> str:
    # The pinned binary emits a JSON template with line comments.
    template = run(work, "sail_riscv_sim", "--rv32", "--print-default-config")
    config = json.loads(re.sub(r"//.*", "", template))
    config["base"]["hpmevent_width_bits"] = 32
    config["base"]["mstatus"].update(fs_legal_states="ExtContext_Off",
                                      vs_legal_states="ExtContext_Off")
    config["memory"]["physaddr_bits"] = 32
    ram, = [r for r in config["memory"]["regions"] if r["attributes"]["mem_type"] == "MainMemory"]
    if int(ram["base"]["value"], 16) != BASE:
        raise ValueError("unexpected RAM address")
    ram["size"]["value"] = hex(SIZE)
    ext = config["extensions"]
    for settings in [*ext.values(), *ext["Stateen"].values()]:
        for key in ("supported", "mutable_misa"):
            if key in settings:
                settings[key] = False
    ext["V"]["support_level"] = "Disabled"
    (work / "sail.json").write_text(json.dumps(config, sort_keys=True, indent=2) + "\n")
    isa = run(work, "sail_riscv_sim", "--config", "sail.json", "--print-isa-string").strip()
    if isa != "rv32i_zvl32b_zvl64b_zvl128b_zvl256b":
        raise ValueError(f"unexpected Sail ISA {isa}")
    return isa


def check_bytes(name: str, want: bytes, got: bytes) -> str:
    if len(got) != len(want):
        raise ValueError(f"{name}: expected {len(want)} bytes, got {len(got)}")
    for offset, (a, b) in enumerate(zip(want, got)):
        if a != b:
            raise ValueError(f"{name}: address {BASE + offset:#x} expected {a:#x}, got {b:#x}")
    return sha256(got).hexdigest()


def read_ram(work: Path) -> bytes:
    lines = (work / "final.hex").read_text().splitlines()
    return b"".join(struct.pack("<I", int(line, 16)) for line in lines if not line.startswith("//"))


def replay(work: Path, pico: Path, linker: str) -> dict:
    sail = shutil.which("sail_riscv_sim")
    if sail is None:
        raise FileNotFoundError("sail_riscv_sim")
    files = [pico / "picorv32.v", pico / "COPYING", Path(sail),
             HERE / "sum.S", HERE / "link.ld", HERE / "pico_tb.sv"]
    hashes = {path.name: digest(path) for path in files}
    tools = {}
    for tool, version in (("clang", "21.1.8"), (linker, "21.1.8"), ("llvm-objcopy", "21.1.8"),
                          ("iverilog", "12.0"), ("vvp", "12.0"), ("sail_riscv_sim", "0.17.1")):
        flag = "-V" if tool in ("iverilog", "vvp") else "--version"
        result = subprocess.run([tool, flag], cwd=work, capture_output=True, text=True,
                                check=True, timeout=20)
        lines = (result.stdout + result.stderr).splitlines()
        pattern = rf"(?<![\d.]){re.escape(version)}(?![\d.])"
        found = next((s for s in lines if re.search(pattern, s)), None)
        if not found:
            raise ValueError(f"{tool} requires {version}, got {lines[:2]}")
        tools[Path(tool).name] = found

    run(work, "clang", "--target=riscv32-unknown-elf", "-march=rv32i", "-mabi=ilp32",
        "-mno-relax", "-c", HERE / "sum.S", "-o", "sum.o")
    run(work, linker, "-m", "elf32lriscv", "--no-relax", "-T", HERE / "link.ld",
        "sum.o", "-o", "sum.elf")
    hashes["sum.elf"] = digest(work / "sum.elf")
    run(work, "llvm-objcopy", "-O", "binary", "sum.elf", "image.bin")
    image = (work / "image.bin").read_bytes()
    hashes["image.bin"] = check_bytes("image", INITIAL, image)
    words = struct.unpack("<1024I", image.ljust(SIZE, b"\0"))
    (work / "initial.hex").write_text("".join(f"{word:08x}\n" for word in words))

    isa = sail_config(work)
    hashes["sail.json"] = digest(work / "sail.json")
    run(work, "sail_riscv_sim", "--config", "sail.json", "--stop-at-pc", hex(STOP),
        "--inst-limit", "40", "--dump-memory", "sail", "--trace-instr", "--trace-gpr",
        "--trace-mem", "--trace-output", "sail.trace", "sum.elf")
    reference = sail_trace((work / "sail.trace").read_text())
    compare(expected(), reference)
    # Verify the inferred final next-PC independently by observing the next fetch.
    run(work, "sail_riscv_sim", "--config", "sail.json", "--inst-limit", str(len(reference) + 1),
        "--trace-instr", "--trace-gpr", "--trace-mem", "--trace-output", "stop.trace", "sum.elf")
    witness = sail_trace((work / "stop.trace").read_text())
    compare(reference, witness[:-1])
    if (witness[-1].order, witness[-1].pc, witness[-1].insn) != (len(reference), STOP, WORDS[-1]):
        raise ValueError(f"unexpected Sail stop instruction {witness[-1]}")
    hashes["sail.trace"] = digest(work / "sail.trace")
    hashes["sail.ram"] = check_bytes("Sail", FINAL, (work / "sail.0x80000000.bin").read_bytes())

    build = ("iverilog", "-g2012", "-DRISCV_FORMAL", "-s", "pico_tb")
    sources = (pico / "picorv32.v", HERE / "pico_tb.sv")
    run(work, *build, "-o", "pico", *sources)
    cases = []
    for wait in (0, 2):
        raw = run(work, "vvp", "pico", f"+wait={wait}")
        (work / f"pico-{wait}.trace").write_text(raw)
        rows, bus, cycles = pico_trace(raw)
        faults = inject(reference, rows)
        if bus != [c.memory for c in reference if c.memory]:
            raise ValueError(f"unexpected PicoRV32 data transfers: {bus}")
        hashes[f"pico-{wait}.ram"] = check_bytes("PicoRV32", FINAL, read_ram(work))
        (work / "final.hex").rename(work / f"pico-{wait}.hex")
        cases.append({"ready_every": wait + 1, "cycles": cycles, "commits": len(rows),
                      "bus": bus, "first_divergence": faults})
    # This upstream fault flips RVFI write data without changing RAM. A final
    # memory comparison alone cannot detect it.
    run(work, *build, "-DPICORV32_TESTBUG_004", "-o", "bug", *sources)
    raw = run(work, "vvp", "bug", "+wait=0")
    (work / "bug.trace").write_text(raw)
    bad, _, _ = pico_trace(raw)
    try:
        compare(reference, bad)
    except Divergence as exc:
        if exc.index != 0 or not bad or bad[0].write != (5, BASE + 1):
            raise
    else:
        raise ValueError("missed PicoRV32 RVFI writeback fault")
    hashes["bug.ram"] = check_bytes("RVFI fault", FINAL, read_ram(work))
    (work / "final.hex").rename(work / "bug.hex")

    return {"pico_revision": PICO, "tools": tools, "sail_isa": isa, "sha256": hashes,
            "pc_stop": STOP, "checked_bytes": SIZE, "exit_word": 1,
            "picorv32_testbug_004": {"first_commit": 0, "write": bad[0].write},
            "pico": cases, "matched_commits": [asdict(c) for c in reference]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pico", type=Path, required=True, help="pinned picorv32 checkout")
    parser.add_argument("--linker", default="ld.lld-21")
    parser.add_argument("--json", type=Path)
    parser.add_argument("--keep", type=Path, help="keep intermediates in a new directory")
    args = parser.parse_args()
    if args.keep:
        args.keep.mkdir(parents=True, exist_ok=False)
        report = replay(args.keep.resolve(), args.pico.resolve(), args.linker)
    else:
        with tempfile.TemporaryDirectory() as tmp:
            report = replay(Path(tmp), args.pico.resolve(), args.linker)
    print("PicoRV32 TESTBUG_004: writeback detected at 0 with unchanged RAM")
    if args.json:
        args.json.write_text(json.dumps(report, indent=2) + "\n")
    for row in report["pico"]:
        print(f"PicoRV32 ready every {row['ready_every']} cycle(s): {row['cycles']} cycles, "
              f"{row['commits']} commits, {SIZE} bytes match Sail and oracle, "
              f"faults {row['first_divergence']}")


if __name__ == "__main__":
    main()
