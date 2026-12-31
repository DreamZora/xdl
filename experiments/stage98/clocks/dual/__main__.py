"""Check both(clk), explicit device refusals and the separate HX1K board experiment."""
import argparse
from collections import Counter
from itertools import product
import json
from pathlib import Path
import re
from shutil import copyfile
import sys
from tempfile import TemporaryDirectory

from experiments.stage11.flow import MANIFEST, resolve, tools
from experiments.stage36a.audit import elaborated
from experiments.stage54bind import require, run


HERE = Path(__file__).resolve().parent
SOURCE = Path("examples/clocks/both.xum")
PACKAGE = HERE / "ice40"
ARCHIVE = Path("docs/measurements/stage-98/clocks/dual/results.json")


def schedule(start):
    # The first active edge resets. Exercise all control combinations in
    # each prior state on both edge directions, and while the clock is stopped.
    clk = start
    rows = [(clk, 1, 0, 0), (clk, 0, 1, 1), (1-clk, 0, 0, 1)]
    clk = 1-clk
    for old, rst_n, enable, d in product((0, 1), repeat=4):
        for _ in range(2):
            rows.extend([(1-clk, 1, 1, old), (1-clk, rst_n, enable, d),
                         (clk, rst_n, enable, d), (1-clk, 1, 0, 1-d)])
            clk = 1-clk

    state, last = None, start
    cases, expected = set(), []
    for clk, rst_n, enable, d in rows:
        if state is not None:
            cases.add((state, last, clk, rst_n, enable, d))
        if clk != last:
            if not rst_n:
                state = 0
            elif enable:
                state = d
        expected.append(state)
        last = clk
    require(len(cases) == 64, "missing state, clock or control combination")
    return rows, expected


def interpret(work, compiler, rows, expected):
    events = work / "events.jsonl"
    ports = ["clk", "rst_n", "enable", "d"]
    events.write_text("".join(json.dumps(dict(inputs=dict(zip(ports, row, strict=True)),
                                              expect=dict(q=q))) + "\n"
                              for row, q in zip(rows, expected, strict=True)))
    lines = run(compiler, SOURCE, "--known-bits", "--events", events).splitlines()
    summary = json.loads(lines.pop())
    require(summary == dict(engine="interpreter", status="ok", checked=len(rows), events=len(rows)),
            summary)
    for i, (line, q) in enumerate(zip(lines, expected, strict=True), 1):
        bit = json.loads(line)["after"]["q"]
        require(bit == dict(known=int(q is not None), value=q or 0), (i, q, bit))
    return summary


def simulate(work, filename, rows, expected, model=None, fault=False):
    behavioral = filename.startswith("behavior.")
    top = "EdgeSample" if behavioral else "dual_sample"
    dialect = "-g2012" if filename.endswith(".sv") else "-g2005"
    bench = ["module tb; reg clk, rst_n, enable, d; wire q;",
             f"{top} dut(.clk(clk),.d(d),.enable(enable),.rst_n(rst_n),.q(q));",
             "initial begin",
             # An X -> 0/1 transition in Verilog counts as an edge. Establish
             # clock history with the write disabled before real stimuli.
             f"rst_n=1; enable=0; d=0; #1 clk={rows[0][0]}; #1;"]
    for clk, rst_n, enable, d in rows:
        bench.append(f"rst_n={rst_n}; enable={enable}; d={d}; #5 clk={clk}; #1 $display(\"%b\", q);")
    (work / "tb.v").write_text("\n".join(bench + ["end", "endmodule", ""]))
    run("iverilog", dialect, "-DNO_ICE40_DEFAULT_ASSIGNMENTS", "-s", "tb", "-o", "run.vvp",
        filename, *([model] if model else []), "tb.v", cwd=work)
    active = elaborated(work / "run.vvp")
    actual = run("vvp", "run.vvp", cwd=work).splitlines()
    check = "".join("x" if q is None else str(q) for q in expected)
    require(len(actual) == len(check) and set(actual) <= {"0", "1", "x"}, actual)
    first = 0 if behavioral else next(i for i, q in enumerate(expected) if q is not None)
    errors = [dict(event=i+1, inputs=rows[i], expected=want, observed=got)
              for i, (want, got) in enumerate(zip(check, actual, strict=True))
              if i >= first and want != got]
    require(bool(errors) == fault, (filename, errors[:1]))
    return dict(active=active, checked=len(check)-first, cold="".join(actual[:2]),
                differences=len(errors), first_error=errors[0] if errors else None)


def reject(work, compiler):
    refusals = {}
    for fmt in ("v", "sv", "rtlil", "gates"):
        refusals[fmt] = run(compiler, SOURCE, "--emit", fmt,
                            error="both.xum:4:10: E_TARGET:").strip()
    register = Path("extensions/ice40/register")
    for fmt in ("v", "sv", "binding"):
        refusals["ice40_"+fmt] = run(compiler, SOURCE, "--extension", register,
                                     "--device", "ice40", "--emit", fmt, error="both.xum:4:10: E_TARGET:").strip()
    manifest = (register / "package.toml").read_text()
    require(manifest.count('edge = "rising"') == 1, "unexpected register contract")
    (work / "package.toml").write_text(manifest.replace('edge = "rising"', 'edge = "both"'))
    error = run(compiler, "--extension", work, "--emit", "extension-lock", error="E_BIND: invalid edge")
    refusals["declaration"] = error.split("package.toml: ")[1].strip()
    return refusals


def emit(work, compiler):
    lock = work / "board.lock"
    run(compiler, "--extension", PACKAGE, "--emit", "extension-lock", "-o", lock)
    command = [sys.executable, "-m", "xumi_tools", "extensions", "--extension", PACKAGE,
               "--locked", lock, "--run", "trial.hx1k_dual:map", "--", compiler]
    logical = SOURCE.read_text()
    near_misses = {}
    for old, new in (("both", "falling"), ("low", "high"), ("? d : sample", "? sample : d"),
                     ("bit = 0", "bit = 1"), ("drive q = sample", "drive q = d")):
        require(logical.count(old) == 1, old)
        alt = work / "alt.xum"
        alt.write_text(logical.replace(old, new))
        near_misses[new] = run(*command, alt, error="E_DUAL:").strip()
    circuit = run(*command, SOURCE)
    (work / "top.v").write_text(circuit)
    (work / "masked_reset.v").write_text(circuit.replace("!rst_n | enable", "enable"))
    independent = circuit.replace("value ^ down", "value").replace("value ^ up", "value")
    (work / "independent.v").write_text(independent.replace("up ^ down", "clk ? up : down"))
    for fmt in ("v", "sv"):
        path = "behavior."+fmt
        (work / path).write_text(run(compiler, SOURCE, "--emit", fmt, "--sim-rtl"))
        run("iverilog", "-g2005" if fmt == "v" else "-g2012", "-tnull", path, cwd=work)
    return near_misses


def build(work, base):
    copyfile(PACKAGE / "pins.pcf", work / "pins.pcf")
    run("yosys", "-qp", "read_verilog top.v; synth_ice40 -device hx -top dual_sample -json mapped.json;"
        " check -assert; write_verilog -noattr mapped.v", cwd=work)
    cells = json.loads((work / "mapped.json").read_text())["modules"]["dual_sample"]["cells"]
    mapped = Counter(v["type"] for v in cells.values())
    require(mapped == {"SB_DFFE": 1, "SB_DFFNE": 1, "SB_LUT4": 4}, mapped)
    run(*base, "--json", "mapped.json", "--pcf", "pins.pcf", "--seed", "41", "--freq", "25",
        "--asc", "chip.asc", "--write", "physical.json", "--report", "report.json",
        "--detailed-timing-report", cwd=work)
    run("yosys", "-qp", "read_json physical.json; rename top dual_sample; write_verilog -noattr routed.v",
        cwd=work)
    run("icepack", "chip.asc", "chip.bin", cwd=work)
    run("iceunpack", "chip.bin", "decoded.asc", cwd=work)
    decoded = run("icebox_vlog", "-D", "-d", "tq144", "-p", "pins.pcf", "-n", "dual_sample",
                  "decoded.asc", cwd=work)
    require(decoded.count("always @(posedge clk)") == 1 and decoded.count("always @(negedge clk)") == 1,
            "decoded register edge changed")
    (work / "decoded.v").write_text(decoded)
    report = json.loads((work / "report.json").read_text())
    feedback = [net for net in report["detailed_net_timings"] if net["net"] in ("up", "down")]
    directions = {(net["net"], net["event"].split()[0], dest["event"].split()[0])
                  for net in feedback for dest in net["endpoints"]}
    require(directions == {("up", "posedge", "negedge"), ("down", "negedge", "posedge")}, feedback)
    internal = [path for path in report["critical_paths"] if "<async>" not in (path["from"], path["to"])]
    require(len(internal) == 1, "expected a single worst internal path")
    return dict(target="hx1k-tq144", seed=41, mapped=mapped, fmax_mhz=report["fmax"],
                feedback=feedback, worst_internal=internal[0], utilization=report["utilization"])


def prove(work, compiler, model):
    copyfile(HERE / "proof.v", work / "proof.v")
    flow = ("read_verilog -formal -defer -DNO_ICE40_DEFAULT_ASSIGNMENTS +/ice40/cells_sim.v "
            "{} proof.v; hierarchy -simcheck -top proof; proc; flatten; opt; clk2fflogic; "
            "opt; check -assert; sat ")
    result = {}
    for circuit in ("mapped.v", "decoded.v"):
        raw = run("yosys", "-Q", "-T", "-p", flow.format(circuit)
                  + "-seq 2 -tempinduct -maxsteps 8 -prove ok 1 -verify", cwd=work)
        require("Induction step proven: SUCCESS!" in raw, circuit)
        result[circuit] = dict(seq=2, induction_length=int(re.findall(
            r"Trying induction with length (\d+)", raw)[-1]))

    # Establish the clock, then force one synchronous reset. Let SAT choose
    # the next two edges and controls that expose the missing reset override.
    raw = run("yosys", "-Q", "-T", "-p", flow.format("masked_reset.v")
              + "-seq 4 -set-at 1 clk 0 -set-at 2 clk 1 -set-at 1 rst_n 0 "
              "-prove ok 1 -falsify -show-ports -show dut.q", cwd=work)
    records = re.findall(r"^\s+([1-4])\s+\\(\S+)\s+([01])\s+[01]\s+[01]\s*$", raw, re.M)
    witness = {(int(i), name): int(bit) for i, name, bit in records}
    require([witness[i, "ok"] for i in range(1, 5)] == [1, 1, 1, 0], witness)
    # clk2fflogic samples the previous step's non-clock inputs. Xumi samples
    # the row carrying the edge. The archived rows also test the stopped clock.
    trace = [json.loads(line) for line in (HERE / "reset.jsonl").read_text().splitlines()]
    rows = [tuple(item["inputs"][k] for k in ("clk", "rst_n", "enable", "d")) for item in trace]
    expected = [item["expect"]["q"] for item in trace]
    for step in (2, 3, 4):
        clk, rst_n, enable, d = rows[step]
        require(clk == witness[step, "clk"] and rst_n == witness[step-1, "rst_n"], witness)
        if rst_n or step == 4:
            require(enable == witness[step-1, "enable"], witness)
            if enable:
                require(d == witness[step-1, "d"], witness)
    result["witness"] = interpret(work, compiler, rows, expected)
    failed = simulate(work, "masked_reset.v", rows, expected, model, fault=True)
    require(failed["first_error"]["event"] == 5
            and int(failed["first_error"]["observed"]) == witness[4, "dut.q"], failed)
    result["masked_reset"] = failed["first_error"]
    return result


def check(work, compiler):
    base, model, versions = tools(work, resolve(MANIFEST))
    result = dict(tools=versions["versions"], rejected=reject(work, compiler),
                  near_misses=emit(work, compiler), device=build(work, base))
    result["proof"] = prove(work, compiler, model)
    for start in (0, 1):
        rows, expected = schedule(start)
        paths = dict(interpreter=interpret(work, compiler, rows, expected))
        for design in ("behavior.v", "behavior.sv", "decoded.v"):
            paths[design] = simulate(work, design, rows, expected)
        for design in ("top.v", "mapped.v", "routed.v", "masked_reset.v", "independent.v"):
            fault = design in ("masked_reset.v", "independent.v")
            paths[design] = simulate(work, design, rows, expected, model, fault)
        require(paths["mapped.v"]["active"] == dict(result["device"]["mapped"], dual_sample=1),
                paths["mapped.v"])
        result[f"initial_clk_{start}"] = paths
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    with TemporaryDirectory() as tmp:
        data = check(Path(tmp), args.compiler.resolve(strict=True))
    record = json.dumps(data, indent=2, sort_keys=True) + "\n"
    if args.compare:
        # The seven original rejections name the file before the Xumi migration.
        require(all(line.startswith(f"{SOURCE}:") for line in data["rejected"].values()), data["rejected"])
        previous = record.replace(f"{SOURCE}:", f"{SOURCE.with_suffix('.xdl')}:")
        require(previous == ARCHIVE.read_text(), "different results from archived run")
        print("dual-edge sample: both initial clocks, logical and physical replays passed")
    else:
        print(record, end="")
