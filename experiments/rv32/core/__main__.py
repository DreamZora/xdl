"""Verify the R2 CPU with live RAM, generated RTL and post-synthesis netlists."""

import argparse
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ...stage5.runner import edit
from ...stage6a.oracle import vectors_text
from ...stage7a.runner import check_hierarchy, invoke, success
from ...syntax.verify_rtl import ROOT, run
from .. import contract
from ..__main__ import HERE, PINS
from . import live, rtl, session
from .oracle import GRAPH, cases, vectors

TOP = "Core32.xdl"
MUTATIONS = {
    "wrong_writeback": ("writeback_en ? result : 0", "writeback_en ? (result ^ 1) : 0",
                        5, "rd_data"),
    "repeat_store": ("drive req_valid = requesting",
                     "drive req_valid = requesting | (data_wait & store)", 96, "req_valid"),
}


def digest(data):
    return sha256(data).hexdigest()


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


def faults(work, commands, rows):
    top = work / TOP
    source = top.read_text()
    results = {}
    for name, (old, new, sample, pin) in MUTATIONS.items():
        value = rows[sample-1][1][pin]
        mutated = edit(source, old, new)
        location = mutated[:mutated.index(new)].count("\n") + 1
        detail = (f"sample {sample} phase=after signal={pin} "
                  f"expected={value} actual={value ^ 1}")
        try:
            top.write_text(mutated)
            for engine, command in commands.items():
                result = invoke(work, command, "--sim", "vectors.jsonl")
                pattern = (rf"Core32\.xdl:{location}:\d+: E_MISMATCH: {detail} "
                           r"inputs=.+ in Core32 \{\} \(end column \d+\)\n")
                if result.returncode != 1 or not re.fullmatch(pattern, result.stderr):
                    raise ValueError(f"{engine}: expected {detail}, got {result.stderr[:300]}")
                prefix = result.stdout.splitlines()
                if len(prefix) != sample-1:
                    raise ValueError(f"{engine}: wrong prefix length for {name}")
                for i, line in enumerate(prefix):
                    _, after, before = rows[i]
                    live.observe(line, i+1, before or None, after, name)
            for target in ("sv", "v"):
                result = rtl.check(work, commands["interpreter"], rows, target, (sample, pin))
                if result["actual"] != (value ^ 1):
                    raise ValueError(f"{target}: unexpected fault {result}")
            results[name] = dict(source=f"{TOP}:{location}", instance="Core32",
                                 **fault_context(rows, sample), **result)
        finally:
            top.write_text(source)
    return results


def check(work, compiler, orc, elf, swaps):
    raw = image(work, elf)
    report = dict(r0_elf_sha256=PINS["sum.elf"], image_sha256=digest(raw),
                  input="llvm-objcopy" if elf else "frozen", sources={}, cases={})
    args = [TOP]
    for name in GRAPH:
        file = f"{name}.xdl"
        data = (ROOT / "examples/rv32" / file).read_bytes()
        report["sources"][file] = digest(data)
        (work / file).write_bytes(data)
        if file != TOP:
            args.extend(["--lib", file])
    commands = {"interpreter": [compiler, *args]}
    if orc:
        commands["orc"] = [orc, *args, "--engine", "orc"]
    rows = []
    plans = []
    for case in cases(raw):
        group, summary = vectors(case, rows[-1][1] if rows else {})
        plans.append((case, group, summary))
        report["cases"][case.name] = dict(samples=len(group), commits=len(case.commits),
                                          seed=case.seed, fault=case.fault, **summary)
        rows.extend(group)
    payload = vectors_text(SimpleNamespace(vectors=rows))
    (work / "vectors.jsonl").write_text(payload)
    report.update(samples=len(rows), vectors_sha256=digest(payload.encode()),
                  commits=sum(len(case.commits) for case, _, _ in plans),
                  tools=[run(work, *cmd).splitlines()[0] for cmd in
                         ((compiler, "--version"), ("iverilog", "-V"), ("yosys", "-V"))])
    report["engines"] = {
        name: dict(binary_sha256=digest(command[0].read_bytes()),
                   samples=live.replay(work, command, plans, name))
        for name, command in commands.items()
    }
    command = commands["interpreter"]
    modules = json.loads(success(invoke(work, command, "--emit", "ir")))["definitions"]
    check_hierarchy(modules, GRAPH)
    report["nodes"] = {name: len(module["nodes"]) for name, module in modules.items()}
    report["rtl"] = {target: rtl.check(work, command, rows, target) for target in ("sv", "v")}
    report["mutations"] = faults(work, commands, rows)
    if swaps:
        report["sessions"] = {engine: session.check(work, cmd, engine)
                              for engine, cmd in commands.items()}
    for engine, cmd in commands.items():
        if digest(cmd[0].read_bytes()) != report["engines"][engine]["binary_sha256"]:
            raise ValueError(f"{engine} compiler changed during the run")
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
