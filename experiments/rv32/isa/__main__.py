"""Build five RV32I programs and check the core with independent ISA and bus models."""

import argparse
from collections import Counter
from dataclasses import asdict
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from ..__main__ import run
from ..contract import BASE, SIZE
from ..core.replay import Mutation, command_for, digest, replay
from . import build, cases, model, random_program, references, writeback

# First differing post-edge sample in coverage.S (or its stalled replay).
MUTATIONS = {
    "odd_jalr": Mutation("jalr ? (alu.y & 4294967294) : relative", "jalr ? alu.y : relative",
                         195, "next_pc", BASE+0xBD),
    "unsigned_lb": Mutation("unsigned_load = bit_at(instruction, 14)", "unsigned_load = 1",
                            236, "rd_data", 0xA5),
    "unmasked_read": Mutation("(wb & load) ? read_data", "(wb & load) ? result",
                              808, "mem_data", 1804772800),
}


def programs(work, linker, pico):
    """Build once. Both wait schedules and the external tools use identical bytes."""
    inputs, metadata, assembly = [], {}, {}
    counts = Counter()
    for key in ("coverage", "kernel", *random_program.SEEDS):
        generated = isinstance(key, int)
        name = f"random_{key}" if generated else key
        directory = work / name
        directory.mkdir()
        if generated:
            elf = build.assemble(directory, random_program.source(key), linker)
        else:
            elf = build.build(directory, name, linker)
        image = (directory / "image.bin").read_bytes().ljust(SIZE, b"\0")
        result = model.run(image)
        signature = cases.validate(name, result)
        counts.update(result.names)
        listing = (directory / "disasm.txt").read_text()
        instructions = {int(pc, 16): " ".join(text.split()) for pc, text in re.findall(
            r"^([0-9a-f]+):\s+[0-9a-f]{8}\s+(.+)$", listing, re.M)}
        trace = "".join(json.dumps(asdict(c), sort_keys=True) + "\n" for c in result.commits)
        (directory / "commits.jsonl").write_text(trace)
        metadata[name] = dict(elf_sha256=digest(elf.read_bytes()), image_sha256=digest(image),
                              commits=len(result.commits), trace_sha256=digest(trace.encode()),
                              accesses=sum(bool(c.memory) for c in result.commits),
                              signature=hex(signature) if signature is not None else None,
                              final_sha256=digest(result.final), coverage=sorted(set(result.names)))
        if pico:
            ref = directory / "reference"
            ref.mkdir()
            metadata[name]["external"] = references.check(ref, elf, image, result.commits,
                                                           result.final, pico)
        for case in cases.firmware(name, image, result):
            assembly[case.name] = (metadata[name]["elf_sha256"], instructions)
            inputs.append(case)
    if set(counts) != build.ALLOWED:
        raise ValueError(f"incomplete RV32I retirement set: {set(counts) ^ build.ALLOWED}")
    return inputs, metadata, assembly, dict(sorted(counts.items()))


def context(case, order, assembly):
    if order >= len(case.commits):
        pc = case.commits[-1].next_pc if order else BASE
        return dict(case=case.name, pc=hex(pc), fault=case.fault, request=case.failed_request)
    c = case.commits[order]
    info = dict(case=case.name, order=order, pc=hex(c.pc), insn=hex(c.insn), memory=c.memory)
    if case.name in assembly:
        elf, listing = assembly[case.name]
        info.update(elf_sha256=elf, assembly=listing[c.pc])
    return info


def check(work, compiler, orc, linker, pico):
    inputs, programs_info, assembly, counts = programs(work, linker, pico)
    inputs.extend(cases.stops())

    def fault_context(case, order):
        return context(case, order, assembly)

    report = replay(work, compiler, orc, inputs, MUTATIONS, fault_context)
    report["missing_register_writes"] = writeback.check(work, command_for(compiler))
    report.update(programs=programs_info, retirements_per_instruction=counts,
                  environment_stops={"ecall": 6, "ebreak": 7},
                  seeds=random_program.SEEDS, external_references=bool(pico),
                  build_tools={tool: run(work, tool, "--version").splitlines()[0]
                               for tool in ("clang", linker, "llvm-objcopy", "llvm-objdump")})
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", required=True, type=Path)
    parser.add_argument("--orc", type=Path, help="also check the given LLVM-enabled compiler")
    parser.add_argument("--linker", default="ld.lld-21")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--pico", type=Path, help="pinned PicoRV32 checkout, also run Sail")
    mode.add_argument("--local", action="store_true", help="skip both external ISA references")
    parser.add_argument("--keep", type=Path, help="retain ELF files and traces in a new directory")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        if args.keep:
            args.keep.mkdir(parents=True)
            work = args.keep.resolve()
        result = check(work, args.compiler.resolve(), args.orc and args.orc.resolve(),
                       args.linker, args.pico and args.pico.resolve())
    text = json.dumps(result, indent=2) + "\n"
    if args.json:
        args.json.write_text(text)
        reference = "Sail + PicoRV32" if args.pico else "external models skipped"
        print(f"{reference}, {len(result['cases'])} cases, {result['samples']} samples, "
              f"{result['commits']} commits per path: {', '.join(result['engines'])}, "
              "SV, V, two netlists")
    else:
        print(text, end="")


if __name__ == "__main__":
    main()
