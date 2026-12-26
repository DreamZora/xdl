"""Verify the R2 CPU with live RAM, generated RTL and post-synthesis netlists."""

import argparse
from dataclasses import asdict
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...syntax.verify_rtl import ROOT, run
from .. import contract
from ..__main__ import HERE, PINS
from .oracle import cases
from .replay import Mutation, digest, replay

MUTATIONS = {
    "wrong_writeback": Mutation("writeback_en ? value : 0", "writeback_en ? (value ^ 1) : 0",
                                5, "rd_data", contract.BASE+1),
    "repeat_store": Mutation("drive req_valid = requesting",
                             "drive req_valid = requesting | (data_wait & store)", 96, "req_valid", 1),
}


def image(work, elf):
    r0 = json.loads((ROOT / "docs/measurements/rv32-r0.json").read_text())
    if r0["matched_commits"] != json.loads(json.dumps([asdict(c) for c in contract.expected()])):
        raise ValueError("commit list differs from R0")
    if r0["sha256"]["sum.elf"] != PINS["sum.elf"]:
        raise ValueError("R0 ELF pin changed")
    source = contract.INITIAL
    if elf:
        if digest(elf.read_bytes()) != PINS["sum.elf"]:
            raise ValueError("wrong sum.elf")
        run(work, "llvm-objcopy", "-O", "binary", elf.resolve(), "image.bin")
        source = (work / "image.bin").read_bytes()
    if digest(source) != r0["sha256"]["image.bin"]:
        raise ValueError("R0 load image changed")
    return source


def fault_context(rows, sample):
    # Both mutations target the initial, unstalled sum.S run. Use the original
    # assembly for diagnostics only, never to drive the memory model.
    order = sum(before["retire"] for pins, _, before in rows[:sample] if not pins["rst"])
    c = contract.expected()[order]
    assembly = [line.strip() for line in (HERE / "sum.S").read_text().splitlines()
                if line.startswith("    ") and not line.strip().startswith(".")]
    return dict(order=order, pc=hex(c.pc), insn=hex(c.insn),
                assembly=assembly[(c.pc-contract.BASE)//4], memory=c.memory)


def check(work, compiler, orc, elf, swaps):
    raw = image(work, elf)
    report = dict(r0_elf_sha256=PINS["sum.elf"], image_sha256=digest(raw),
                  input="llvm-objcopy" if elf else "frozen")
    report.update(replay(work, compiler, orc, cases(raw), MUTATIONS, fault_context, swaps=swaps))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--orc", type=Path, help="also run this LLVM-enabled binary with --engine orc")
    parser.add_argument("--elf", type=Path, help="extract the pinned R0 ELF instead of the frozen bytes")
    parser.add_argument("--swaps", action="store_true",
                        help="compare 100 firmware changes in one session with clean builds")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        result = check(Path(tmp), args.compiler.resolve(), args.orc and args.orc.resolve(),
                       args.elf, args.swaps)
    text = json.dumps(result, indent=2) + "\n"
    if args.json:
        args.json.write_text(text)
        print(f"{len(result['cases'])} cases, {result['samples']} samples, {result['commits']} "
              f"commits per path: {', '.join(result['engines'])}, SV, V, two netlists")
    else:
        print(text, end="")


if __name__ == "__main__":
    main()
