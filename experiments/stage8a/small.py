"""Audit both Rust direct outputs with independent vectors and Yosys proofs."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage5.runner import edit
from ..stage7a.runner import check_ports, invoke, success
from ..syntax import check, suite, verilog_probes
from ..syntax.check_lowering import mapped_equivalent
from ..syntax.frontend import compile_source
from ..syntax.ir import width
from ..syntax.verify_rtl import ROOT, ToolFailure, run, write_dut


# The common inventory and interrupt system are rising-edge, synchronous,
# active-high-reset designs. Do not admit other state cells by prefix.
ALLOWED = {
    "rtlil": frozenset("$add $sub $and $or $xor $not $lt $le $gt $ge $eq $ne $mux $sdff".split()),
    "gates": frozenset("$_AND_ $_OR_ $_XOR_ $_NOT_ $_MUX_ $_SDFF_PP0_ $_SDFF_PP1_".split()),
}
VECTORS = "09f0a5be24f2e0daebf055ef4f76fa4c9c1b306a9e23a15e5214baf13d565335"


def check_cells(target, kinds):
    """Check raw cell types after the caller separates any expected user instances."""
    unknown = set(kinds) - ALLOWED[target]
    if unknown:
        raise ValueError(f"{target}: unsupported cells {sorted(unknown)}")


def structure(target, design, modules):
    if set(modules) != {design.name}:
        raise ValueError(f"{target}: expected only {design.name}, got {sorted(modules)}")
    module = modules[design.name]
    inputs = {key: width(value) for key, value in design.inputs.items()}
    outputs = {key: width(value) for key, value in design.outputs.items()}
    check_ports(module, inputs, outputs)
    cells = module["cells"].values()
    kinds = Counter(cell["type"] for cell in cells)
    check_cells(target, kinds)
    if target == "gates" and any(len(bits) != 1 for cell in cells
                                for bits in cell["connections"].values()):
        raise ValueError("multi-bit gate pin")
    state = sum(len(cell["connections"].get("Q", ())) for cell in cells)
    expected = sum(map(width, design.registers.values()))
    if state != expected:
        raise ValueError(f"{target}: expected {expected} register bits, got {state}")
    return dict(cells=dict(kinds), state_bits=state)


def inventory():
    cases = list(suite.cases(("next",), examples=ROOT / "examples"))
    data = json.dumps(cases, sort_keys=True, separators=(",", ":"))
    if sha256(data.encode()).hexdigest() != VECTORS:
        raise ValueError("reference configurations or vectors changed")
    return cases


def nested():
    for w in (1, 2, 8, 33, 65):
        yield "sizing", dict(W=w), list(verilog_probes.vectors(w))


def source(name):
    if name == "sizing":
        return verilog_probes.SIZING
    return (ROOT / "examples" / name / "next.xdl").read_text()


def emit(work, binary, target, text, params):
    # Run the Rust compiler with an empty PATH, before starting any EDA tool.
    (work / "input.xdl").write_text(text)
    args = [binary, "input.xdl", "--emit", target]
    for key, value in params.items():
        args.extend(("-P", f"{key}={value}"))
    code = success(invoke(work, args))
    if not code.strip():
        raise ValueError(f"{target}: empty output")
    return code


def same_cycle(work, design):
    # No retiming. Match shared state points before technology mapping.
    run(work, "yosys", "-q", "-p",
        f"read_verilog -sv reference.sv; rename {design.name} gold; "
        f"read_rtlil candidate.il; rename {design.name} gate; "
        "proc; opt_clean; equiv_make gold gate equiv; hierarchy -top equiv; "
        "select -assert-any t:$equiv; equiv_simple; equiv_status -assert")


def replay(work, design, target, vectors, *, mismatch=None):
    # This process reads only the candidate. Capture raw cells before synth.
    run(work, "yosys", "-q", "-p",
        f"read_rtlil candidate.il; hierarchy -check -top {design.name}; check -assert; "
        "write_json raw.json; write_verilog -noattr raw.v; "
        f"synth -top {design.name} -noabc; check -assert; "
        "select -assert-none t:$mem*; write_verilog -noattr synth.v")
    modules = json.loads((work / "raw.json").read_text())["modules"]
    stats = structure(target, design, modules)
    for artifact in ("raw.v", "synth.v"):
        write_dut(work, (work / artifact).read_text(), "v")
        try:
            check.simulate(work, design, vectors, "v")
        except ToolFailure as exc:
            if not mismatch or exc.tool != "vvp" or exc.code != 1 or mismatch not in str(exc):
                raise
        else:
            if mismatch:
                raise ValueError(f"{target}: {artifact} missed {mismatch}")
    return stats


def check_case(work, binary, name, params, vectors):
    text = source(name)
    # The prototype supplies only port and register widths and the clock contract.
    design = (compile_source(text, params) if name == "sizing"
              else suite.pin_contract(name, params))
    reference = emit(work, binary, "sv", text, params)
    write_dut(work, reference, "sv", stem="reference")
    mode = "induction" if design.domains else "sat"
    entry = dict(name=name, params=params, samples=len(vectors),
                 source_sha256=sha256(text.encode()).hexdigest(),
                 sv_sha256=sha256(reference.encode()).hexdigest())
    for target in ALLOWED:
        try:
            code = emit(work, binary, target, text, params)
            (work / "candidate.il").write_text(code)
            stats = replay(work, design, target, vectors)
            if name != "sizing":
                same_cycle(work, design)
                mapped_equivalent(work, design)
                stats.update(before="equiv_simple", mapped=mode)
            entry[target] = dict(stats, bytes=len(code.encode()),
                                 sha256=sha256(code.encode()).hexdigest())
        except Exception as exc:
            raise RuntimeError(f"{name} {params} {target}: {exc}") from exc
    return entry


FAULTS = {
    "duplicate_grant": ("arbiter", "= won_a\n", "= won_b\n",
                        "sample 2: grant_a=0 expected_grant_a=1 inputs=011"),
    "wrong_reset": ("counter", "uint[W] = 0", "uint[W] = 1",
                    "sample 1: value=0001 expected_value=0000 inputs=101"),
    "wrong_step": ("counter", "count +% 1", "count +% 2",
                   "sample 2: value=0010 expected_value=0001 inputs=001"),
}


def reject(work, design, proof, marker):
    try:
        proof(work, design)
    except ToolFailure as exc:
        if exc.tool != "yosys" or exc.code != 1 or marker not in str(exc):
            raise
        return
    raise ValueError(f"{design.name}: {proof.__name__} missed the mutation")


def mutations(work, binary):
    detected = {}
    defaults = {name: vectors for name, params, vectors in inventory() if not params}
    for key, (name, old, new, mismatch) in FAULTS.items():
        text = source(name)
        design = suite.pin_contract(name, {})
        reference = emit(work, binary, "sv", text, {})
        write_dut(work, reference, "sv", stem="reference")
        bad = edit(text, old, new)
        detected[key] = {}
        for target in ALLOWED:
            code = emit(work, binary, target, bad, {})
            (work / "candidate.il").write_text(code)
            replay(work, design, target, defaults[name], mismatch=mismatch)
            reject(work, design, same_cycle, "unproven $equiv")
            reject(work, design, mapped_equivalent, "proof did fail")
            detected[key][target] = dict(sha256=sha256(code.encode()).hexdigest(),
                                         before="unproven", mapped="failed", first_error=mismatch)
    return detected


def verify(binary, quick):
    digest = sha256(binary.read_bytes()).hexdigest()
    tools = [run(Path.cwd(), binary, "--version").splitlines()[0]]
    tools.extend(run(Path.cwd(), tool, "-V").splitlines()[0] for tool in ("iverilog", "yosys"))
    cases = inventory()
    probes = list(nested())
    if quick:
        cases = [case for case in cases if case[0] in ("adder", "arbiter", "counter") and not case[1]]
        probes = probes[-1:]
    results = []
    for case in cases + probes:
        with TemporaryDirectory() as tmp:
            results.append(check_case(Path(tmp), binary, *case))
    with TemporaryDirectory() as tmp:
        faults = mutations(Path(tmp), binary)
    if sha256(binary.read_bytes()).hexdigest() != digest:
        raise ValueError("compiler changed during replay")
    common = results[:len(cases)]
    modes = Counter(case["rtlil"]["mapped"] for case in common)
    samples = sum(len(v) for _, _, v in cases)
    sizing = sum(len(v) for _, _, v in probes)
    if not quick and (len(common), samples, sizing, modes) != (36, 3746, 190, {"sat": 10, "induction": 26}):
        raise ValueError("incomplete direct-output coverage")
    print(f"{len(common)} configurations, {samples} samples and {sizing} sizing samples per "
          f"raw and synthesized target, {dict(modes)} mapped proofs, {len(faults)} mutations rejected")
    return dict(compiler=digest, quick=quick, tools=tools, proofs_per_target=dict(modes),
                samples=samples, sizing_samples=sizing, cases=results, faults=faults)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", required=True, type=Path)
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    binary = args.compiler.resolve(strict=True)
    if args.json and args.json.resolve() == binary:
        parser.error("choose a separate output path")
    report = verify(binary, args.quick)
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
