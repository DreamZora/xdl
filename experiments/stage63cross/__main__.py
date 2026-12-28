"""Rebuild F40 against the original scene, implicit input trial and explicit reset trial."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess

from xdl_tools.coverage import require
from xdl_tools.extensions import resolve
from xdl_tools.project import digest

from ..mac.__main__ import command, interface
from ..mac.oracle import FAULTS, INPUTS, OUTPUTS, chain
from ..stage5.runner import edit
from ..stage6a.oracle import vectors_text, verify_trace
from ..syntax.check import simulate
from ..syntax.verify_rtl import ToolFailure, run, write_dut
from . import HERE, edits, sta


def simulate_export(work, case, fmt, rtl, fault=None):
    if fmt in ("rtlil", "gates"):
        (work/"design.il").write_text(rtl)
        run(work, "yosys", "-qp", "read_rtlil design.il; hierarchy -check -top Mac2; "
            "check -assert; write_verilog -noattr from_il.v")
        rtl = (work/"from_il.v").read_text()
        fmt = "v"
    write_dut(work, rtl, fmt)
    try:
        simulate(work, case, case.vectors, fmt, simulation_timeout=120)
    except ToolFailure as exc:
        if fault and exc.tool == "vvp":
            index, pin, actual = fault
            expected = case.vectors[index-1][1][pin]
            width = OUTPUTS[pin]
            line = f"sample {index}: {pin}={actual:0{width}b} expected_{pin}={expected:0{width}b} "
            if line in str(exc):
                return
        raise
    require(not fault, f"missed {fault} in {fmt}")


def logic(work, exe, name, build, case):
    work.mkdir()
    edits.prepare(work)
    cmd = [*command(exe, "Mac2"), "--timing", "board.xdlt"]
    if name != "scene":
        cmd += ["--timing", "reset.xdlt"]
    if name == "input":
        (work/"reset.xdlt").write_text(edits.INPUT)
    (work/"samples.jsonl").write_text(vectors_text(case))
    args = ["--sim", "samples.jsonl"]
    trace = run(work, *cmd, *args)
    verify_trace(case, trace)
    exports = {}
    for fmt in edits.FORMATS:
        text = run(work, *cmd, "--emit", fmt)
        require(text == build[fmt], "session vs standalone export")
        exports[fmt] = sha256(text.encode()).hexdigest()
        simulate_export(work, case, fmt, text)

    faults = {}
    for label, (module, before, after, first) in {
        "clear": ("Mac1", "reg held: uint[8] = 0", "reg held: uint[8] = 1", (1, "weight0", 1)),
        "bypass": FAULTS["bypass_neighbor"],
    }.items():
        path = work/f"{module}.xdl"
        old = path.read_text()
        path.write_text(edit(old, before, after))
        index, pin, actual = first
        expected = case.vectors[index-1][1][pin]
        detail = f"sample {index} phase=after signal={pin} expected={expected} actual={actual}"
        ret = subprocess.run([*cmd, *args], cwd=work, capture_output=True, text=True, timeout=10)
        require(ret.returncode == 1 and len(ret.stdout.splitlines()) == index-1
                and "E_MISMATCH: "+detail+" " in ret.stderr, ret.stderr)
        for fmt in edits.FORMATS:
            simulate_export(work, case, fmt, run(work, *cmd, "--emit", fmt), first)
        faults[label] = detail
        path.write_text(old)
    return dict(stimulus=digest(work/"samples.jsonl"), trace=sha256(trace.encode()).hexdigest(),
                outputs=exports, faults=faults, cycles=len(case.vectors),
                resets=sum(row[0]["rst"] for row in case.vectors))


def inputs():
    files = [*edits.FILES, HERE/"scene.toml", HERE.parent/"mac/oracle.py"]
    return {str(path.relative_to(HERE.parents[1])): digest(path) for path in files}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for flag in ("old", "input", "compiler", "liberty", "out"):
        cli.add_argument("--"+flag, type=Path, required=True)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    programs = dict(scene=args.old.resolve(), input=args.input.resolve(), candidate=args.compiler.resolve())
    work = args.out.resolve()
    work.mkdir(parents=True)
    tools = {key: digest(Path(shutil.which(key))) for key in ("sta", "iverilog", "vvp", "yosys", "yosys-abc")}
    package = HERE.parents[1]/"extensions/ihp/sg13g2"
    tools["sg13g2_lock"] = sta.identity(resolve([package], base=package).lock())
    checksums = {name: digest(exe) for name, exe in programs.items()}
    files = inputs()
    builds, history = edits.compare(work, programs)
    case = interface("Mac2", INPUTS, OUTPUTS, chain())
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = {name: pool.submit(logic, work/("logic-"+name), exe, name, builds[name], case)
                for name, exe in programs.items()}
        views = sta.exercise(work, args.liberty, builds)
        logic_results = {name: job.result() for name, job in jobs.items()}
    require(all(row == logic_results["scene"] for row in logic_results.values()), "hardware changed")
    require(views["input"] == views["scene"], "different paths on input trial")
    require(checksums == {name: digest(exe) for name, exe in programs.items()}
            and files == inputs(), "source or compiler changed")
    summary = dict(tools=tools, models=sta.LIBRARIES, compilers=checksums, inputs=files, edits=history,
                   logic=logic_results, sta=views)
    (work/"results.json").write_text(json.dumps(summary, indent=2, sort_keys=True)+"\n")
    if args.compare:
        old = json.loads((HERE/"results.json").read_bytes())
        old["compilers"] = checksums
        require(summary == old, "different F40 evidence")
    for name, row in views.items():
        print(name, sum(v["checks"] for v in row["views"].values()), "checks",
              sum(sum(v["violations"].values()) for v in row["views"].values()), "negative slacks")


if __name__ == "__main__":
    main()
