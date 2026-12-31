"""Independent instruction/bus and signed micro-rotation oracles."""
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from types import SimpleNamespace

from ..baselines import cordic, runner
from ..example_history import ROOT
from ..rv32.core import oracle as core
from ..rv32.isa.__main__ import programs
from ..rv32.isa.cases import stops
from ..rv32.parts import oracle as parts
from ..stage5.runner import edit
from ..stage6a.oracle import vectors_text, verify_trace
from ..stage7a.runner import invoke, success

HERE = Path(__file__).resolve().parent
CPU = SimpleNamespace(GRAPH=core.GRAPH, INPUTS=core.INPUTS, OUTPUTS=core.OUTPUTS,
                      SOURCES=tuple(f"examples/rv32/{name}.xdl" for name in core.GRAPH))
SPEC = {"cpu": CPU, "dsp": cordic}
LEAVES = {"cpu": ("Alu32", "Imm32", "Lane32"), "dsp": ("Cordic", "CordicShift")}
FAULTS = {"cpu": (95, "after", "rd_data", 1 << 31, 0), "dsp": cordic.FAULTS["logical"][-1]}


def digest(data):
    return sha256(data).hexdigest()


def design(key, root, linker):
    if key == "dsp":
        rows, info = cordic.suite()
    else:
        folder = root / "firmware"
        folder.mkdir()
        firmware, images, _, counts = programs(folder, linker, None)
        rows, runs = [], {}
        for case in [*firmware, *stops()]:
            # Only the first reset lacks a pre-edge sample. The testbench
            # packs a placeholder there but compares every subsequent reset.
            group, stats = core.vectors(case, rows[-1][1] if rows else core.IDLE)
            rows.extend(group)
            runs[case.name] = dict(samples=len(group), commits=len(case.commits),
                                   fault=case.fault, seed=case.seed,
                                   stalls=stats["stalls"], requests=stats["requests"])
        info = dict(runs=runs, instructions=counts, programs={
            name: {k: metadata[k] for k in ("image_sha256", "trace_sha256", "final_sha256")}
            for name, metadata in images.items()})
        if rows[94][1]["insn"] != 0x004198b3:  # sll x17,x3,x4
            raise ValueError("lost SLL by 63")
    n, _, pin, want, _ = FAULTS[key]
    if rows[n-1][1][pin] != want:
        raise ValueError("changed sensitivity test")
    case = runner.interface(SPEC[key], rows)
    info.update(samples=len(rows), vectors_sha256=digest(vectors_text(case).encode()))
    return case, info


def replacement(key, variant, name):
    if variant in ("shared", "factored") and name == "Alu32":
        name = "Shared"
    elif variant == "factored" and name == "Lane32":
        name = "Factored"
    return HERE / key / (name + ".xum")


def prepare(work, compiler, key, variant, faulty=False):
    work.mkdir()
    command = runner.project(work, compiler, SPEC[key], source_root=ROOT)
    if variant != "explicit":
        for name in LEAVES[key]:
            copyfile(replacement(key, variant, name), work / (name + ".xum"))
    if faulty:
        if key == "cpu":
            file = "Alu32.xum"
            if variant == "explicit":
                old, new = "op == 1 ? l16 :", "op == 1 ? ((b < 32) ? l16 : 0) :"
            else:
                old, new = "shl(a, amount)", "shl(a, b)"
        else:
            file, old, new, _ = cordic.FAULTS["logical"]
            if variant != "explicit":
                old, new = "sar(value, amount)", "shr(value, amount)"
        path = work / file
        path.write_text(edit(path.read_text(), old, new))
    return command


def simulate(work, command, case, fault=None):
    if fault:
        case = SimpleNamespace(**(vars(case) | {"vectors": case.vectors[:fault[0]]}))
    text = vectors_text(case)
    (work / "vectors.jsonl").write_text(text)
    proc = invoke(work, command, "--sim", "vectors.jsonl", "--batch-size", "128", timeout=120)
    if fault:
        return dict(diagnostic=runner.check_fault(proc, command, case, fault),
                    first_difference=list(fault))
    verify_trace(case, success(proc))
    return dict(samples=len(case.vectors), vectors_sha256=digest(text.encode()))


def simulate_parts(work, compiler):
    return {name: simulate(work, [compiler, name+".xum"], SimpleNamespace(vectors=list(generate())))
            for name, generate in (("Alu32", parts.alu_vectors), ("Lane32", parts.lane_vectors),
                                   ("Imm32", parts.imm_vectors))}
