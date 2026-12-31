"""Run a single hardware path. Neither the compiler nor Yosys sees the oracle."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...stage5.runner import edit
from ...stage8a.small import emit
from ...syntax.check import packed
from ...syntax.verify_rtl import check_language, run, write_dut, yosys_read
from ..storage.__main__ import FAULTS
from ..storage.oracle import Case, cases
from ..storage.rtl import bench, compare
from .audit import direct, mapped, module_for, shape, state_bits

TARGETS = ("sv", "v", "rtlil", "gates")
CORPUS = "a9ad44d293aa1565d42365d06c21b33f7d8be4d33a9f8cdb2d581bb2cce10d09"


def inventory(quick):
    """Pin inputs and expectations, including the exact order, before any replay."""
    digest = sha256()
    tasks = {}
    for case in cases():
        rows = case.rows()
        digest.update(json.dumps([case.name, rows], sort_keys=True, separators=(",", ":")).encode())
        if not quick or case.width == 8 and (case.depth == 3 or case.mode == "fifo" and case.depth == 1):
            tasks[case.name] = (case, case.source(), rows, None)
    if digest.hexdigest() != CORPUS:
        raise ValueError("changed input, expected values or inventory")
    for name, (mode, depth, old, new, diff) in FAULTS.items():
        case = Case(mode, 8, depth)
        _, source, rows, _ = tasks[case.name]
        tasks[name] = (case, edit(source, old, new), rows, diff)
    return tasks


def synthesize(work, case, target, text, initial=None, *, forwarding=False):
    if target in ("v", "sv"):
        write_dut(work, text, target)
        read = yosys_read(target) + "; proc"
        # Infer bit enables from separately written lanes before counting ports.
        inspect = "opt; memory_share; memory_collect; opt_clean; check -assert; write_json raw.json"
        original = f"dut.{target}"
    else:
        (work / "dut.il").write_text(text)
        read = "read_rtlil dut.il"
        inspect = "write_json raw.json; write_verilog -noattr raw.v"
        original = "raw.v"
    # Keep synthesis independent of structural inspection.
    start = f"{read}; hierarchy -check -top {case.top}; check -assert; "
    run(work, "yosys", "-q", "-p", start + inspect, timeout=120)
    run(work, "yosys", "-q", "-p",
        start + f"synth -top {case.top} -flatten -noabc; "
        "check -assert; scc -expect 0; select -assert-none t:$mem*; "
        "write_json mapped.json; write_verilog -noattr mapped.v", timeout=120)

    def load(label):
        return module_for(case, json.loads((work / f"{label}.json").read_text())["modules"])

    raw = load("raw")
    if target in ("sv", "v"):
        shape(case, raw, initial)
    else:
        direct(case, target, raw, initial, forwarding=forwarding)
        check_language(work, "v", "raw")
    check_language(work, "v", "mapped")
    return original, dict(raw_cells=Counter(cell["type"] for cell in raw["cells"].values()),
                          mapped=mapped(load("mapped")))


def replay(work, case, rows, original, expected):
    inputs, _ = case.ports
    (work / "inputs.bin").write_text("".join(packed(inputs, row["inputs"]) + "\n" for row in rows))
    (work / "tb.sv").write_text(bench(case, len(rows)))
    for artifact in (original, "mapped.v"):
        run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", artifact, "tb.sv")
        actual = compare(case, rows, run(work, "vvp", "sim"))
        if actual != expected:
            raise ValueError(f"{artifact} expected first difference {expected}, got {actual}")


def verify(binary, name, task, target, rtlil_forwarding=False):
    case, source, rows, expected = task
    with TemporaryDirectory(prefix="xumi-bank-") as tmp:
        work = Path(tmp)
        try:
            code = emit(work, binary, target, source, case.params)
            # A mutation may change the read policy without changing the reference case.
            forward = target == "rtlil" and rtlil_forwarding and "read_new(" in source
            original, costs = synthesize(work, case, target, code, forwarding=forward)
            if forward:
                costs["extra_state_bits"] = 3*case.width+2
            replay(work, case, rows, original, expected)
        except Exception as exc:
            raise RuntimeError(f"{name} {case.name} {target}: {exc}") from exc
    return dict(sha256=sha256(code.encode()).hexdigest(), bytes=len(code.encode()), **costs)


def describe(task):
    case, source, rows, expected = task
    return dict(config=case.name, samples=len(rows), first_difference=expected,
                source_sha256=sha256(source.encode()).hexdigest(), state_bits=state_bits(case),
                hardware={})
