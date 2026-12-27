"""Replay two sources, round-robin arbitration and a buffered UART in five paths."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ..stage5.runner import edit
from ..stage6a.oracle import verify_trace
from ..stage7a import session
from ..stage7a.runner import check_hierarchy, check_ports, invoke, success
from ..syntax import check
from ..syntax.verify_rtl import ToolFailure, run, write_dut, yosys_read
from .oracle import FAULTS, INPUTS, OUTPUTS, SOURCES, TOP, score, stimulus, vectors

DOMAIN = SimpleNamespace(clock="clk", edge="rising", reset="rst", active_high=True, async_sync=False)
DESIGN = SimpleNamespace(name=TOP, inputs=dict(clk=1, **INPUTS), outputs=OUTPUTS,
                         domains={"default": DOMAIN}, latch=None)


def hierarchy(div):
    fifo = "Fifo2$W$8"
    uart = f"UartTx$DIV${div}"
    return {TOP: dict(a=fifo, b=fifo, grant="Grant", uart=uart), "Grant": {},
            fifo: {}, uart: dict(queue=fifo)}


def snapshot(work, cmd, proc, div, rebuilt):
    data = {}
    for mode in ("ir", "sv", "v"):
        warm = session.request(proc, {"DIV": div}, mode)
        session.compare(warm, invoke(work, cmd, "--emit", mode), mode, ())
        expected = rebuilt if mode == "ir" else set()
        if (set(warm["rebuilt"]) != expected or
                set(warm["reused"]) != hierarchy(div).keys() - expected):
            raise ValueError(f"unexpected cache result for {mode}: {warm['rebuilt']}")
        data[mode] = warm[mode]
    check_hierarchy(data["ir"]["definitions"], hierarchy(div))
    return data


def synthesize(work, target, div):
    run(work, "yosys", "-q", "-p",
        f"{yosys_read(target)}; hierarchy -check -top {TOP}; proc; check -assert; "
        "write_json hierarchy.json; flatten -noscopeinfo; check -assert; scc -expect 0; "
        f"synth -top {TOP} -noabc; check -assert; write_json mapped.json; "
        "write_verilog -noattr mapped.v")
    hierarchy_json = json.loads((work / "hierarchy.json").read_text())["modules"]
    check_hierarchy(hierarchy_json, hierarchy(div), netlist=True)
    check_ports(hierarchy_json[TOP], DESIGN.inputs, OUTPUTS)
    cells = json.loads((work / "mapped.json").read_text())["modules"][TOP]["cells"].values()
    # Reuse the exact same testbench, including full before/after pin checks.
    run(work, "iverilog", "-g2012", "-s", check.BENCH_TOP, "-o", "mapped",
        "mapped.v", "tb.sv")
    if "PASS" not in run(work, "vvp", "mapped").splitlines():
        raise ValueError("post-synthesis replay did not complete")
    return dict(cells=len(cells), dffs=sum("DFF" in c["type"] for c in cells))


def replay(work, cmd, data, div, rows, fault=None):
    expected = None
    if fault:
        _, _, sample, pin, bad = FAULTS[fault]
        good = rows[sample-1][2][pin]
        expected = f"sample {sample}: {pin}={bad} expected_{pin}={good} inputs="
        # A top-level symptom and the mutation site are distinct. Resolve the
        # latter via the actual instance and the expression span in typed IR.
        definitions = data["ir"]["definitions"]
        top = definitions[TOP]
        driver = top["nodes"][top["signals"][pin]["drive"]]
        loc = driver["at"]
        source = f"{top['source']}:{loc['line']}:{loc['column']}"
        block = definitions[top["instances"]["grant"]["definition"]]
        name, field = ("choose_b", "bind") if pin == "source_b" else ("take_a", "drive")
        changed = block["nodes"][block["signals"][name][field]]["at"]
        if FAULTS[fault][1] not in (work / block["source"]).read_text().splitlines()[changed["line"]-1]:
            raise ValueError("stale mutation location")
        site = f"{TOP}.grant.{name} {block['source']}:{changed['line']}:{changed['column']}"
    case = SimpleNamespace(vectors=[(i, after, before or after) for i, before, after in rows])
    (work / "rows.jsonl").write_text(stimulus(rows, checks=bool(fault)))
    sim = invoke(work, cmd, "--sim", "rows.jsonl")
    if fault:
        prefix = (f"{source}: E_MISMATCH: sample {sample} phase=after signal={pin} "
                  f"expected={good} actual={bad} inputs=")
        if (sim.returncode != 1 or not sim.stderr.startswith(prefix)
                or len(sim.stdout.splitlines()) != sample - 1):
            raise ValueError(f"wrong first error, expected {prefix}, got {sim.stderr[:400]}")
        result = dict(first_sample=sample, observed=pin, expected=good, actual=bad,
                      driver=source, injected_at=site)
    else:
        trace = success(sim)
        verify_trace(case, trace, checks=False)
        decoded = [json.loads(line) for line in trace.splitlines()[:-1]]
        result = score(((pins, record["before"], record["after"])
                        for (pins, _, _), record in zip(rows, decoded, strict=True)), div)
    for target in ("sv", "v"):
        write_dut(work, data[target], target)
        try:
            check.simulate(work, DESIGN, case.vectors, target)
        except ToolFailure as error:
            if not fault or error.tool != "vvp" or expected not in str(error):
                raise
        else:
            if fault:
                raise ValueError(f"{target} missed {fault}")
            result[target] = dict(**synthesize(work, target, div), rtl_bytes=len(data[target].encode()))
    return result


def exercise(work, compiler, div):
    cmd = [compiler, SOURCES[0].name]
    for p in SOURCES[1:]:
        cmd.extend(["--lib", p.name])
    rows = list(vectors(div))
    for path in SOURCES:
        (work / path.name).write_bytes(path.read_bytes())
    with subprocess.Popen([*cmd, "--session"], cwd=work, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        cmd.extend(["-P", f"DIV={div}"])
        original = snapshot(work, cmd, proc, div, set(hierarchy(div)))
        stats = replay(work, cmd, original, div, rows)
        stats["faults"] = {}
        grant = work / "Grant.xdl"
        for fault, (before, after, n, *_) in FAULTS.items():
            grant.write_text(edit(SOURCES[1].read_text(), before, after))
            changed = snapshot(work, cmd, proc, div, {TOP, "Grant"})
            stats["faults"][fault] = replay(work, cmd, changed, div, rows[:n+1], fault)
            grant.write_bytes(SOURCES[1].read_bytes())
            if snapshot(work, cmd, proc, div, {TOP, "Grant"}) != original:
                raise ValueError(f"artifacts did not recover after {fault}")
        out, err = proc.communicate(timeout=10)
        if proc.returncode or out or err:
            raise ValueError(f"unexpected session exit: {proc.returncode}, {out}, {err}")
    return dict(div=div, samples=len(rows), stimulus=sha256(stimulus(rows).encode()).hexdigest(),
                **stats)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    compiler = args.compiler.resolve(strict=True)
    if args.json and args.json.exists() and args.json.samefile(compiler):
        cli.error("output would overwrite compiler")

    def inputs():
        return {p.name: sha256(p.read_bytes()).hexdigest() for p in SOURCES}

    sources = inputs()
    identity = sha256(compiler.read_bytes()).hexdigest()
    with TemporaryDirectory() as tmp:
        results = [exercise(Path(tmp), compiler, div) for div in (3, 8)]
    if identity != sha256(compiler.read_bytes()).hexdigest() or sources != inputs():
        raise ValueError("candidate or sources changed")
    report = dict(compiler=identity, sources=sources, results=results)
    if args.json:
        args.json.write_text(json.dumps(report, indent=2) + "\n")
    for result in results:
        print(f"DIV={result['div']} {result['samples']} samples across interpreter, SV, V and "
              f"both mapped netlists. Dropped on reset: {result['dropped']}.")
        for fault, info in result["faults"].items():
            print(f"  {fault} sample {info['first_sample']} {info['observed']} at {info['driver']}, "
                  f"injected at {info['injected_at']}")


if __name__ == "__main__":
    main()
