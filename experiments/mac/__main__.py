"""N1a self-checking runs on the selected compiler, both dialects and synthesized logic."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ..example_history import ROOT as HISTORY
from ..stage5.runner import edit
from ..stage6a.oracle import vectors_text, verify_trace
from ..stage7a.runner import check_hierarchy, check_ports, invoke, success
from ..syntax.check import simulate
from ..syntax.verify_rtl import ToolFailure, run, write_dut, yosys_read
from .oracle import FAULTS, INPUTS, OUTPUTS, SEED, SOURCES, chain, products

GRAPH = {"Mac2": {"first": "Mac1", "second": "Mac1"}, "Mac1": {"mul": "Mul8"}, "Mul8": {}}
DIALECTS = ("sv", "v")


def stages():
    yield "Mul8", dict(a=8, b=8), dict(product=16), products()

    def one():
        def pins(y):
            return None if y is None else dict(weight=y["weight0"], act_out=y["act0"], sum_out=y["sum0"])

        for p, old, new in chain():
            yield (dict(rst=p["rst"], load=p["load0"], w=p["w0"], act=p["act"], psum=p["psum"]),
                   pins(old), pins(new))

    yield "Mac1", dict(rst=1, load=1, w=8, act=8, psum=32), dict(weight=8, act_out=8, sum_out=32), one()
    yield "Mac2", INPUTS, OUTPUTS, chain()


def interface(top, inputs, outputs, rows):
    if "rst" in inputs:
        domains = {"sync": SimpleNamespace(clock="clk", reset="rst", active_high=True,
                                            edge="rising", async_sync=False)}
        inputs = dict(clk=1, **inputs)
        # The first pre-reset placeholder is never observed in either testbench.
        vectors = [(p, new, old or dict.fromkeys(outputs, 0)) for p, old, new in rows]
    else:
        domains = {}
        vectors = [(p, new) for p, _, new in rows]
    return SimpleNamespace(name=top, inputs=inputs, outputs=outputs,
                           domains=domains, latch=None, vectors=vectors)


def rtl_check(work, dut, target, case, fault=None):
    write_dut(work, dut, target)
    try:
        simulate(work, case, case.vectors, target)
    except ToolFailure as exc:
        if fault and exc.tool == "vvp":
            sample, pin, actual = fault
            width = case.outputs[pin]
            expected = case.vectors[sample-1][1][pin]
            msg = f"sample {sample}: {pin}={actual:0{width}b} expected_{pin}={expected:0{width}b} "
            if msg in str(exc):
                return
        raise
    if fault:
        raise ValueError(f"missed {target} fault {fault}")
    top = case.name
    log = run(work, "yosys", "-p",
              f"{yosys_read(target)}; synth -top {top} -flatten -noabc; check -assert; "
              "ltp -noff; write_json net.json; write_verilog -noattr net.v")
    net = json.loads((work / "net.json").read_text())["modules"][top]
    check_ports(net, case.inputs, case.outputs)
    cells = net["cells"].values()
    dffs = sum("DFF" in c["type"] for c in cells)
    if dffs != {"Mul8": 0, "Mac1": 48, "Mac2": 96}[top]:
        raise ValueError(f"{top}: unexpected DFF count {dffs}")
    depth, = re.findall(rf"Longest topological path in {top} \(length=(\d+)\)", log)
    write_dut(work, (work / "net.v").read_text(), "v")
    # A flattened Horner chain can exceed the usual 30 s in event-driven vvp.
    simulate(work, case, case.vectors, "v", simulation_timeout=120)
    return dict(rtl_bytes=len(dut.encode()), cells=len(cells), dffs=dffs, depth=int(depth))


def command(binary, top, *, suffix=".xum"):
    files = [p.stem + suffix for p in SOURCES]
    args = [binary, top + suffix]
    for lib in files[files.index(args[1])+1:]:
        args += ["--lib", lib]
    return args


def validate(work, binary, case):
    cmd = command(binary, case.name, suffix=".xdl")
    trace = vectors_text(case)
    (work / "vectors.jsonl").write_text(trace)
    verify_trace(case, success(invoke(work, cmd, "--sim", "vectors.jsonl")))
    ir = json.loads(success(invoke(work, cmd, "--emit", "ir")))
    definitions = ir["definitions"] if "definitions" in ir else {case.name: ir}
    names = [path.stem for path in SOURCES]
    check_hierarchy(definitions, {n: GRAPH[n] for n in names[names.index(case.name):]})
    nodes = {name: len(d["nodes"]) for name, d in definitions.items()}
    result = dict(samples=len(case.vectors), stimulus_sha256=sha256(trace.encode()).hexdigest(),
                  nodes_per_definition=nodes)
    for target in DIALECTS:
        text = success(invoke(work, cmd, "--emit", target))
        if case.name == "Mac2" and not all(token in text for token in
                                           ("first$sum_out", "second$sum_out", "xumi:Mac2.xdl:")):
            raise ValueError(f"{target}: missing hierarchy or source name")
        result[target] = rtl_check(work, text, target, case)
    return result


def fault_checks(work, binary, case):
    cmd = command(binary, case.name, suffix=".xdl")
    records = {}
    for name, (module, before, after, fault) in FAULTS.items():
        path = work / f"{module}.xdl"
        source = path.read_text()
        path.write_text(edit(source, before, after))
        sample, pin, actual = fault
        expected = case.vectors[sample-1][1][pin]
        msg = f"sample {sample} phase=after signal={pin} expected={expected} actual={actual}"
        result = invoke(work, cmd, "--sim", "vectors.jsonl")
        if (result.returncode != 1 or len(result.stdout.splitlines()) != sample-1
                or not re.match(r"Mac2.xdl:\d+:\d+: E_MISMATCH: " + re.escape(msg) + " ", result.stderr)):
            raise ValueError(f"{name}: expected {msg}, got {result.stderr}")
        for target in DIALECTS:
            text = success(invoke(work, cmd, "--emit", target))
            rtl_check(work, text, target, case, fault)
        path.write_text(source)
        records[name] = dict(source=path.name, line=source[:source.index(before)].count("\n")+1,
                             first_error=msg)
    return records


def rejected(work, binary):
    path = work / "Mul8.xdl"
    source = path.read_text()
    expr = next(line for line in source.splitlines() if "drive product" in line)
    results = {}
    for name, bad, code in [("multiply", "a * b", "E_CONST"), ("narrow", "a", "E_TYPE"),
                            ("index", "bit_at(a, 8)", "E_RANGE")]:
        path.write_text(edit(source, expr, "    drive product = " + bad))
        result = invoke(work, command(binary, "Mac2", suffix=".xdl"), "--emit", "sv")
        if (result.returncode != 1 or result.stdout or code not in result.stderr
                or "Mul8.xdl:" not in result.stderr or "Mac2.first.mul" not in result.stderr):
            raise ValueError(f"bad diagnostic {name}: {result.stderr}")
        results[name] = result.stderr.strip()
    path.write_text(source)
    return results


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    binary = args.compiler.resolve(strict=True)
    candidate = sha256(binary.read_bytes()).hexdigest()
    versions = {}
    for tool, flag in [(binary, "--version"), ("iverilog", "-V"), ("yosys", "-V")]:
        versions[Path(tool).name] = subprocess.check_output(
            [tool, flag], stderr=subprocess.STDOUT, text=True).splitlines()[0]
    report = dict(compiler_sha256=candidate, versions=versions, seed=SEED)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        original = HISTORY / "examples/mac"
        for variant, mul in [("tree", original / "Mul8.xdl"), ("linear", original / "linear/Mul8.xdl")]:
            sources = {}
            for path in (original / "Mac2.xdl", original / "Mac1.xdl", mul):
                data = path.read_bytes()
                (work / path.name).write_bytes(data)
                sources[path.name] = dict(sha256=sha256(data).hexdigest(), lines=len(data.splitlines()))
            result = report[variant] = dict(sources=sources)
            for top, inputs, outputs, rows in stages():
                case = interface(top, inputs, outputs, rows)
                result[top] = validate(work, binary, case)
                print(variant, top, len(case.vectors), "interpreter, SV, V and both netlists matched",
                      flush=True)
                if top == "Mac2":
                    result["faults"] = fault_checks(work, binary, case)
            result["diagnostics"] = rejected(work, binary)
    if sha256(binary.read_bytes()).hexdigest() != candidate:
        raise ValueError("compiler changed during checks")
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
