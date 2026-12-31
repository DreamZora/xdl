"""Measure silent wrong outputs on the packed shift-register form of Product."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess

from ..stage54bind import require, run
from ..stage54bind.trials import digest
from ..stage59dsp.replay import BENCH, MODEL, vectors
from ..stage59source.__main__ import ROWS, events, interpret

HERE = Path(__file__).resolve().parent
SOURCE = HERE / "Product.xum"
CASES = [(mode, depth) for mode in (1, 2) for depth in (2, 3)]
CHECKS = 3 * ROWS + 1


# Pass numbers for the two pinned builds. Verify the corresponding log
# headers too, so a changed script cannot silently move these snapshots.
SNAPSHOTS = {"stock": 25, "updated": 29}


def replay(folder, model, rtl):
    run("iverilog", "-g2005", "-DNO_ICE40_DEFAULT_ASSIGNMENTS", "-s", "bench",
        f"-Pbench.ROWS={ROWS}", "-o", "sim", model, rtl, BENCH, cwd=folder)
    return run("vvp", "sim", cwd=folder)


def isolate(folder, program, model, variant, depth):
    index = SNAPSHOTS[variant]
    log = (folder / "synth.log").read_text()
    for header, step in ((index, "ICE40_DSP"), (index+1, "ALUMACC")):
        require(f"2.{header}. Executing {step} pass" in log, "unexpected pass sequence")
    # Newer dumps omit black boxes. Restore just their port directions.
    lib = "read_verilog -lib +/ice40/cells_sim.v; " if variant == "updated" else ""
    run(program, "-qp", lib + "read_rtlil before.il; check -assert Product; "
        "write_verilog -noattr before.v", cwd=folder)
    require(replay(folder, model, "before.v") == f"PASS {ROWS} {CHECKS}\n", "before packing")
    after = subprocess.run([program, "-qp", lib + "read_rtlil after.il; check -assert Product"],
                           cwd=folder, capture_output=True, text=True, timeout=60)
    (folder / "after.log").write_text(after.stderr)
    bits = range(16 * (depth - 1), 16 * depth)
    require(after.returncode == 1 and "Found 16 problems" in after.stderr and all(
        rf"Product.\history [{bit}] is used but has no driver." in after.stderr for bit in bits
    ), (folder, after.returncode, after.stderr[:400]))
    return dict(before_checks=CHECKS, undriven_history=[bits.start, bits.stop-1])


def probe(work, program, variant, model, rows, depth):
    folder = work / variant
    folder.mkdir()
    shutil.copyfile(work / "dut.il", folder / "dut.il")
    command = "read_rtlil dut.il; "
    if variant == "keep":
        command += "select -assert-count 1 w:product; setattr -set keep 1 w:product; "
    if variant != "plain":
        command += "synth_ice40 -device u -top Product -dsp; "
    command += "check -assert; write_json net.json; write_verilog -noattr mapped.v"
    dumps = []
    if variant in SNAPSHOTS:
        index = SNAPSHOTS[variant]
        dumps = ["-P", f"2.{index}:before.il", "-P", f"2.{index+1}:after.il"]
    run(program, *dumps, "-ql", "synth.log", "-p", command, cwd=folder)
    top = json.loads((folder / "net.json").read_bytes())["modules"]["Product"]
    cells = Counter(c["type"] for c in top["cells"].values())
    zero = top["ports"]["result"]["bits"] == ["0"] * 16
    require(zero == bool(dumps), f"{folder}: changed packing behavior")
    snapshot = isolate(folder, program, model, variant, depth) if dumps else {}
    report = replay(folder, model, "mapped.v")
    entry = dict(cells=cells, zero=zero, observations=CHECKS, **snapshot)
    success = f"PASS {ROWS} {CHECKS}\n"
    if not zero:
        require(report == success, (folder, report[:200]))
        return entry
    # Replay the same binary with unchanged stimuli against a constant-zero
    # trace. This classifies and counts failures, never credits a pass.
    require(not cells and report.startswith("DIFF "), (folder, report[:200]))
    zero_work = folder / "zero"
    zero_work.mkdir()
    (folder / "vectors.hex").write_text("".join(r[:5] + "00000000\n" for r in rows))
    require(run("vvp", "../sim", cwd=zero_work) == success, f"{folder}: output not always zero")
    entry.update(first=report.splitlines()[0], mismatches=sum(bool(e[-1]) for e in events(rows)))
    return entry


def trial(work, compiler, updated, model, mode, depth):
    work.mkdir()
    shutil.copyfile(SOURCE, work / "Product.xum")
    cmd = [compiler, "Product.xum", "-P", f"MODE={mode}", "-P", f"STAGES={depth}"]
    (work / "dut.il").write_text(run(*cmd, "--emit", "rtlil", cwd=work))
    rows = list(vectors(mode == 2, depth))
    (work / "vectors.hex").write_text("".join(rows))
    case = dict(mode=mode, stages=depth, rtlil=digest(work/"dut.il"), vectors=digest(work/"vectors.hex"))
    for variant in ("plain", "stock", "updated", "keep"):
        program = updated if variant == "updated" else "yosys"
        case[variant] = probe(work, program, variant, model, rows, depth)
        print(work.name, variant, case[variant], flush=True)
    case["interpreter"] = interpret(work, cmd, rows)
    return case


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("compiler", "updated", "out"):
        cli.add_argument("--" + key, required=True, type=Path)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True)
    compiler, updated = (p.resolve(strict=True) for p in (args.compiler, args.updated))
    model = Path(os.environ.get("XUMI_ICE_ROOT", "/usr")).resolve() / "share/yosys/ice40/cells_sim.v"
    require(digest(model) == MODEL, "unexpected model")
    tools = {k: digest(Path(shutil.which(k))) for k in ("yosys", "iverilog", "vvp")}
    tools.update(compiler=digest(compiler), model=MODEL, stock=run("yosys", "-V").strip(),
                 updated=run(updated, "-V").strip())
    with ThreadPoolExecutor(4) as pool:
        jobs = [pool.submit(trial, out / f"m{m}d{d}", compiler, updated, model, m, d) for m, d in CASES]
        cases = [job.result() for job in jobs]
    report = dict(cases=cases, tools=tools, source=digest(SOURCE), bench=digest(BENCH))
    (out / "results.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    if args.compare:
        expected = json.loads((HERE / "results.json").read_bytes())
        expected["tools"]["compiler"] = tools["compiler"]
        require(expected == report, "packed shift-register results changed")


if __name__ == "__main__":
    main()
