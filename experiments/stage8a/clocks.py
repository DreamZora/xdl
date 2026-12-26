"""Replay event clocks, specializations, constraints and UART from both direct outputs."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage5.runner import edit
from ..stage6b import runner as events
from ..stage6c.runner import board_args, verify_error
from ..stage7a import oracle as pairs
from ..stage7a.runner import check_hierarchy, check_ports, hierarchy, interface, invoke, success
from ..stage7b import oracle as boards
from ..stage7b.runner import verify_report
from ..stage7c import rtl as serial, runner as uart
from ..syntax.check import run_tb, simulate
from ..syntax.verify_rtl import check_language, run
from .clocks_check import check_clock
from .clocks_extra import fixtures
from .small import check_cells

TARGETS = ("rtlil", "gates")


def lower(work, command, top, target):
    # Compile without Yosys on PATH. Only the verification process reads IL.
    text = success(invoke(work, command, "--emit", target))
    if ("--no-source-comments" in command) == (r"attribute \src " in text):
        raise ValueError(f"{target}: wrong source attributes")
    (work / "input.il").write_text(text)
    run(work, "yosys", "-q", "-p",
        f"read_rtlil input.il; hierarchy -check -top {top}; check -assert; "
        "write_json raw.json; write_verilog -noattr raw.v; "
        f"synth -top {top} -noabc; check -assert; write_json mapped.json; "
        "write_verilog -noattr mapped.v")
    result = dict(sha256=sha256(text.encode()).hexdigest())
    stages = {}
    for phase in ("raw", "mapped"):
        check_language(work, "v", phase)
        modules = json.loads((work / f"{phase}.json").read_text())["modules"]
        # Check primitive types separately for clocks with non-default resets.
        if phase == "raw" and len(modules) > 1:
            check_cells(target, (c["type"] for m in modules.values() for c in m["cells"].values()
                                 if c["type"] not in modules))
        result[phase + "_cells"] = {k: len(v["cells"]) for k, v in modules.items()}
        stages[phase] = modules
    return result, stages


def event(work, binary, target, case, *, fault=False, comments=True):
    source = case.source.read_text()
    if fault:
        source = edit(source, "enable ? d : sample", "enable ? !d : sample")
    (work / "input.xdl").write_text(source)
    (work / "tb.sv").write_text(events.bench(case))
    command = [binary, "input.xdl"]
    if not comments:
        command.append("--no-source-comments")
    result, stages = lower(work, command, case.top, target)
    for phase, modules in stages.items():
        result["state_bits"] = check_clock(case, modules, target, mapped=phase == "mapped")
        run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", phase + ".v", "tb.sv")
        events.verify_rtl(case, run(work, "vvp", "sim"), fault)
    if fault:
        result["first_difference"] = events.FAULT_DETAIL
    else:
        result["events"] = len(case.events)
    return result


def pair(work, binary, target, sample, *, board=None):
    width = sample.case.params["W"]
    design = interface(width)
    files = {"Pair.xdl": sample.source, "Lane.xdl": pairs.LANE.read_text(),
             "Counter.xdl": sample.leaf}
    args = [binary, "Pair.xdl", "--lib", "Lane.xdl", "--lib", "Counter.xdl", "-P", f"W={width}"]
    checks = {}
    if board:
        constraints = {"Pair.xdlt": board.board, **dict(board.extras)}
        files = {"Pair.xdl": board.top, "Lane.xdl": board.lane, "Counter.xdl": board.leaf,
                 **constraints}
        args += board_args(constraints)
    for name, source in files.items():
        (work / name).write_text(source)
    if board:
        if board.code:
            verify_error(board, invoke(work, args, "--emit", target))
            return dict(diagnostic=board.code)
        checks = verify_report(board, success(invoke(work, args, "--emit", "timing")))
        plain = success(invoke(work, args[:args.index("--timing")], "--emit", target))
        if plain != success(invoke(work, args, "--emit", target)):
            raise ValueError("timing constraints changed hardware")
    result, stages = lower(work, args, "Pair", target)
    for phase, modules in stages.items():
        if phase == "raw":
            check_hierarchy(modules, hierarchy(width), netlist=True)
            check_ports(modules["Pair"], design.inputs, design.outputs)
            # The 7b fixture renames the leaf clock. Check the actual wire
            # identity, not just the binding recorded in the timing report.
            for name, module in modules.items():
                for site, cell in module["cells"].items():
                    if cell["type"] in modules:
                        pin = "sys" if board and board.name == "renamed" and site == "counter" else "clk"
                        if cell["connections"][pin] != module["ports"]["clk"]["bits"]:
                            raise ValueError(f"{name}.{site}.{pin} is not driven by clk")
        (work / "dut.v").write_bytes((work / (phase + ".v")).read_bytes())
        simulate(work, design, sample.case.vectors, "v")
    return dict(result, samples=len(sample.case.vectors), **checks)


def bank(work, binary, target):
    (work / "Bank.xdl").write_text(pairs.bank())
    (work / "Counter.xdl").write_text(pairs.COUNTER.read_text())
    (work / "tb.sv").write_text(pairs.testbench())
    args = [binary, "Bank.xdl", "--lib", "Counter.xdl"]
    result, stages = lower(work, args, "Bank", target)
    for phase, modules in stages.items():
        if phase == "raw":
            check_hierarchy(modules, hierarchy(None), netlist=True)
            check_ports(modules["Bank"], dict(clk=1, rst=1, en=64),
                        {f"q{i}": width for i, width in enumerate(pairs.WIDTHS)})
        (work / "dut.v").write_bytes((work / (phase + ".v")).read_bytes())
        run_tb(work, "v")
    return dict(result, lanes=len(pairs.WIDTHS), edges=pairs.BANK_EDGES)


def transmit(work, binary, target, div, fault):
    source = uart.TOP.read_text()
    (work / "UartTx.xdl").write_text(uart.shorten(source) if fault else source)
    (work / "Fifo2.xdl").write_text(uart.FIFO.read_text())
    cases = [uart.schedule(name, div) for name in uart.CASES if (name == "fault") == fault]
    result, stages = lower(work, uart.command(binary, div), "UartTx", target)
    for phase, modules in stages.items():
        if phase == "raw":
            serial.check_structure(modules)
        for case in cases:
            serial.prepare(work, case.inputs)
            rows = serial.simulate(work, phase + ".v", len(case.inputs))
            details = uart.check(case, rows)
            result[case.name] = details if fault else len(rows)
    return result


def suite(work, binary, target):
    cases = {c.name: c for c in events.CASES}
    traces = {name: event(work, binary, target, case) for name, case in cases.items()
              if name != "both"}
    extra = event(work, binary, target, cases["level"], comments=False)
    release = {}
    for case in fixtures(work):
        events.exercise(work, binary, "interpreter", "trace", case)
        release[case.name] = event(work, binary, target, case)
    errors = dict(
        dual_edge=events.exercise(work, binary, target, "synthesis_refusal", cases["both"]),
        cdc=events.exercise(work, binary, target, "cdc", cases["level"]),
        rising=event(work, binary, target, cases["rising"], fault=True))
    samples = {s.name: s for s in pairs.pairs()}
    hierarchy_cases = {name: pair(work, binary, target, s) for name, s in samples.items()}
    constraints = {b.name: pair(work, binary, target, samples["base"], board=b)
                   for b in boards.CASES if b.name in ("renamed", "wide_conflict")}
    serial_cases = {}
    for div in uart.DIVISORS:
        serial_cases[div] = transmit(work, binary, target, div, False)
        errors[f"uart{div}"] = transmit(work, binary, target, div, True)
    return dict(events=traces, no_comments=extra, synchronizers=release, pairs=hierarchy_cases,
                bank=bank(work, binary, target), constraints=constraints,
                uart=serial_cases, mutations=errors)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", required=True, type=Path)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    binary = args.compiler.resolve(strict=True)
    if args.json and args.json.resolve() == binary:
        parser.error("choose a separate output file")
    list(events.jobs())  # Validate the original 6b inventory and event fingerprint.
    if pairs.fingerprint() != pairs.DIGEST or boards.fingerprint() != boards.DIGEST:
        raise ValueError("7a or 7b references changed")
    uart.validate_inputs()
    tools = [run(Path.cwd(), binary, "--version").splitlines()[0]]
    tools.extend(run(Path.cwd(), tool, "-V").splitlines()[0] for tool in ("iverilog", "yosys"))
    report = dict(compiler=sha256(binary.read_bytes()).hexdigest(), tools=tools)
    for target in TARGETS:
        with TemporaryDirectory() as tmp:
            report[target] = suite(Path(tmp), binary, target)
        print(f"{target}: raw and synthesized clock, Pair, Bank and UART replays passed", flush=True)
    if sha256(binary.read_bytes()).hexdigest() != report["compiler"]:
        raise ValueError("compiler changed during clock replay")
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
