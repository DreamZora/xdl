"""Prove Merge against an independent state machine and replay SAT counterexamples."""
import argparse
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from experiments.rtl_map.audit import require
from experiments.stage7a.runner import check_ports, invoke, success
from experiments.syntax.verify_rtl import ROOT, run, write_dut, yosys_read
from ..mutations import apply
from ..oracle import expected

HERE = Path(__file__).resolve().parent
INPUTS = dict(rst=1, req=2, a=3, b=3, ro=1)
OUTPUTS = dict(grant=2, vo=1, dout=3)
CHECKS = {
    "reset": "-seq 2 -set-at 1 rst 1 -prove-skip 1 -prove state_equal 1",
    "step": "-seq 2 -set-at 1 state_equal 1 -prove-skip 1 -prove state_equal 1",
    "pins": "-seq 1 -set state_equal 1 -prove pins_equal 1",
    "exclusion": "-seq 1 -prove exclusive 1",
    "accounting": "-seq 2 -prove-skip 1 -prove transition_ok 1",
    "bounded": "-seq 8 -set-at 1 rst 1 -prove-skip 1 -prove pins_equal 1 "
               "-prove exclusive 1 -prove transition_ok 1",
}
FAULTS = {"double": (2, "exclusive"), "swap": (3, "transition_ok"), "rotate": (4, "pins_equal")}


def clock_check(design):
    """SAT advances every FF per step. Only admit these positive-edge clk FFs."""
    check_ports(design, {"clk": 1, **INPUTS}, OUTPUTS)
    clock = design["ports"]["clk"]["bits"]
    q = []
    for cell in design["cells"].values():
        kind = cell["type"]
        if "DFF" not in kind.upper():
            continue
        pins = cell["connections"]
        if kind == "$_SDFF_PP0_":
            require(pins["C"] == clock, cell)
        else:
            require(kind in ("$dff", "$sdff") and pins["CLK"] == clock
                    and int(cell["parameters"]["CLK_POLARITY"], 2) == 1, cell)
        q.extend(pins["Q"])
    state = design["netnames"]["favor_b"]["bits"] + design["ports"]["dout"]["bits"]
    state += design["ports"]["vo"]["bits"]
    require(len(set(q)) == len(q) == 5 and set(q) == set(state), (q, state))


def solve(work, cmd, fmt, fault):
    dut = success(invoke(work, cmd, "--emit", fmt))
    if fmt in ("sv", "v"):
        write_dut(work, dut, fmt)
        read = yosys_read(fmt)
    else:
        (work / "dut.il").write_text(dut)
        read = "read_rtlil dut.il"
    # Expose, never cut or force, the one state bit not already observable.
    script = [read, "hierarchy -check -top Merge", "proc", "flatten", "check -assert",
              "write_json design.json", "select -assert-count 1 Merge/w:favor_b",
              "expose -dff Merge/w:favor_b", "read_verilog check.v",
              "hierarchy -check -top Check", "proc", "flatten", "opt_clean", "check -assert"]
    checks = list(CHECKS) if not fault else []
    if fault == "rotate":
        # A wrong tie-breaker can still preserve all local stream invariants.
        checks = ["exclusion", "accounting"]
    script.extend("sat -verify -timeout 20 " + CHECKS[k] for k in checks)
    if fault:
        depth, prop = FAULTS[fault]
        script.append(f"sat -falsify -timeout 20 -seq {depth} -set rst 0 -set-at 1 rst 1 "
                      f"-set-at 1 req 0 -prove-skip 1 -prove {prop} 1 "
                      "-show-inputs -show grant -show vo -show dout -show selection")
    log = run(work, "yosys", "-QT", "-p", "; ".join(script), timeout=60)
    clock_check(json.loads((work / "design.json").read_text())["modules"]["Merge"])
    require(log.count("SAT proof finished - no model found: SUCCESS!") == len(checks)
            and log.count("SAT proof finished - model found: FAIL!") == int(bool(fault))
            and log.count("No constraints for initial state found.") == len(checks) + bool(fault),
            log[-1000:])
    return checks, log


def json_lines(rows):
    return "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows)


def first_error(rows, actual):
    for i, (row, observed) in enumerate(zip(rows, actual, strict=True), 1):
        for phase, key in (("before", "before"), ("after", "expect")):
            if key not in row:
                continue
            for pin in OUTPUTS:
                want, got = row[key][pin], observed[phase][pin]
                if want != got:
                    return i, (f"E_MISMATCH: sample {i} phase={phase} signal={pin} "
                               f"expected={want} actual={got}")
    raise ValueError("SAT counterexample did not fail in the interpreter")


def replay(work, cmd, log, fault):
    depth, prop = FAULTS[fault]
    frames = [{} for _ in range(depth)]
    for pos, name, value in re.findall(r"^\s*(\d+)\s+\\(\w+)\s+(\d+)", log, re.M):
        frames[int(pos)-1][name] = int(value)
    inputs = [{name: frame[name] for name in INPUTS} for frame in frames]
    rows = expected(inputs)
    (work / "stimulus.jsonl").write_text(json_lines(dict(inputs=i) for i in inputs))
    actual = [json.loads(line) for line in
              success(invoke(work, cmd, "--sim", "stimulus.jsonl")).splitlines()]
    require(actual.pop() == dict(samples=depth, checked=0, engine="interpreter", status="ok"),
            "incomplete raw trace")
    for frame, row, observed in zip(frames[1:], rows[1:], actual[1:], strict=True):
        require(observed["before"] == {name: frame[name] for name in OUTPUTS}, frame)
        require(row["before"]["grant"] == frame["selection"], frame)
    vectors = json_lines(rows)
    (work / "witness.jsonl").write_text(vectors)
    result = invoke(work, cmd, "--sim", "witness.jsonl")
    index, first = first_error(rows, actual)
    require(result.returncode == 1 and first + " inputs=" in result.stderr
            and len(result.stdout.splitlines()) == index - 1, result.stderr)
    # Restore the Xumi design and demand a fully checked replay of these exact inputs.
    (work / "Merge.xum").write_text((HERE.parent / "Merge.xum").read_text())
    ok = success(invoke(work, cmd, "--sim", "witness.jsonl")).splitlines()
    require(len(ok) == depth + 1 and json.loads(ok[-1]) ==
            dict(samples=depth, checked=depth, engine="interpreter", status="ok"), ok)
    return dict(property=prop, depth=depth, failure=first, restored=depth), vectors


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--out", type=Path, default=Path("target/stage98/properties/formal"))
    args = cli.parse_args()
    args.out.mkdir(exist_ok=True, parents=True)
    cmd = [args.compiler.resolve(strict=True), "Merge.xum", "--library-root", ROOT / "stdlib"]
    source = (HERE.parent / "Merge.xum").read_text()
    cases = {}
    with TemporaryDirectory(prefix="xumi-98-formal-") as folder:
        work = Path(folder)
        (work / "check.v").write_text((HERE / "check.v").read_text())
        for fmt in ("v", "sv", "rtlil", "gates"):
            (work / "Merge.xum").write_text(source)
            proven, _ = solve(work, cmd, fmt, None)
            cases[fmt] = dict(proven=proven, counterexamples={})
            for fault in FAULTS:
                (work / "Merge.xum").write_text(apply(source, fault))
                verified, log = solve(work, cmd, fmt, fault)
                witness, vectors = replay(work, cmd, log, fault)
                path = args.out / f"{fmt}-{fault}.jsonl"
                path.write_text(vectors)
                cases[fmt]["counterexamples"][fault] = dict(witness, proven=verified, trace=path.name)
        report = dict(checks=CHECKS, formats=cases, yosys=run(work, "yosys", "-V").strip(),
                      xumi=run(work, cmd[0], "--version").strip())
    (args.out / "results.json").write_text(json.dumps(report, indent=2) + "\n")
    print(f"{len(cases)} exports proved; {len(cases)*len(FAULTS)} witnesses replayed in {args.out}")


if __name__ == "__main__":
    main()
