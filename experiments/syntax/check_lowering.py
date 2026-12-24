"""Compare direct RTLIL and gates with the original RTL and independent event benches."""

import argparse
from collections import Counter
import json
from pathlib import Path
from subprocess import TimeoutExpired
from tempfile import TemporaryDirectory

from . import check, check_channels, check_clocks, check_edges, check_fifo, check_instances
from . import check_ram, verilog_probes
from .frontend import compile_source
from .outputs import INTERMEDIATE
from .project import Project
from .suite import VARIANTS, cases
from .verify_rtl import ROOT, ToolFailure, run


def source(path):
    return (ROOT / "examples" / (path + ".xdl")).read_text()


def equivalent(work, name):
    # Match named state points before technology mapping, without retiming.
    run(work, "yosys", "-q", "-p",
        f"read_verilog -sv reference.sv; rename {name} gold; "
        f"read_rtlil candidate.il; rename {name} gate; "
        "proc; opt_clean; equiv_make gold gate equiv; hierarchy -top equiv; "
        "equiv_simple; equiv_status -assert")


def mapped_equivalent(work, design):
    # Restrict the SAT step to the common suite's single synchronous edge.
    # Start from arbitrary state, sample reset in step 1 and prove equality
    # from step 2 on. No equal-initial-state assumption in the base case.
    options = ""
    if design.domains:
        domain, = design.domains.values()
        if (domain.edge, domain.clock, domain.reset, domain.active_high, domain.async_sync) != (
                "rising", "clk", "rst", True, False):
            raise ValueError("mapped proof requires clk with synchronous active-high rst")
        options = "-set-at 1 rst 1 -seq 1 -tempinduct -maxsteps 4"
    run(work, "yosys", "-q", "-p",
        f"read_verilog -sv reference.sv; rename {design.name} gold; "
        f"read_rtlil candidate.il; rename {design.name} gate; "
        "proc; opt; techmap; opt_clean; equiv_make -make_assert gold gate equiv; "
        "hierarchy -top equiv; select -assert-any t:$assert; "
        f"sat -verify -prove-asserts {options}")


def netlist(work, name, code, target, *, shape=None):
    # Never load the reference RTL into the synthesis or replay processes.
    (work / "candidate.il").write_text(code)
    run(work, "yosys", "-q", "-p",
        f"read_rtlil candidate.il; hierarchy -check -top {name}; check -assert; "
        f"write_json raw.json; synth -top {name} -noabc; check -assert; "
        "select -assert-none t:$mem*; write_verilog -noattr dut.sv")
    modules = json.loads((work / "raw.json").read_text())["modules"]
    cells = [cell for module in modules.values() for cell in module["cells"].values()]
    if target == "gates":
        invalid = {c["type"] for c in cells if not c["type"].startswith("$_")
                   and c["type"] not in modules}
        if invalid:
            raise ValueError(f"non-gate cells {sorted(invalid)}")
    expected = [(*shape, 1, 1, 0, 1)] if shape and target == "rtlil" else []
    keys = ("SIZE", "WIDTH", "RD_PORTS", "WR_PORTS", "RD_CLK_ENABLE", "WR_CLK_ENABLE")
    actual = [tuple(int(c["parameters"][k], 2) for k in keys)
              for c in cells if c["type"] == "$mem_v2"]
    if actual != expected:
        raise ValueError(f"memory ports {actual}, expected {expected}")
    return modules


def negative_control(work, target):
    text = source("arbiter/next")
    incorrect = text.replace("= won_a\n", "= won_b\n")
    if text == incorrect:
        raise AssertionError("missing mutation site")
    (work / "reference.sv").write_text(compile_source(text).rtl())
    mutant = compile_source(incorrect)
    (work / "candidate.il").write_text(mutant.rtl(target=target))
    try:
        equivalent(work, mutant.name)
    except ToolFailure as exc:
        if exc.tool == "yosys" and exc.code == 1 and "unproven $equiv" in str(exc):
            return
        raise
    raise AssertionError("duplicate grant was not rejected")


def reject_bad_state(work, target):
    text = source("counter/next")
    (work / "reference.sv").write_text(compile_source(text).rtl())
    for original, wrong in (("uint[W] = 0", "uint[W] = 1"), ("count +% 1", "count +% 2")):
        if text.count(original) != 1:
            raise AssertionError(f"missing mutation site {original}")
        d = compile_source(text.replace(original, wrong))
        (work / "candidate.il").write_text(d.rtl(target=target))
        try:
            mapped_equivalent(work, d)
        except ToolFailure as exc:
            if exc.tool != "yosys" or exc.code != 1 or "proof did fail" not in str(exc):
                raise
        else:
            raise AssertionError(f"mapped proof missed {wrong}")


def storage():
    for w in (1, 8, 17):
        for depth in (1, 3, 5, 8, 9):
            for policy in check_ram.POLICIES:
                text = check_ram.select_mode(source("storage/ram"), policy)
                bench, _ = check_ram.testbench(w, depth, policy)
                yield "ram", text, dict(W=w, D=depth), policy, bench
        for depth in (*check_fifo.DEPTHS, 16):
            samples = list(check_fifo.vectors(w, depth))
            yield "fifo", source("storage/fifo"), dict(W=w, D=depth), "", samples
        for depth in (2, 4, 8):
            bench = check_channels.testbench("AsyncFifo", w, depth)
            yield "async_fifo", source("storage/async_fifo"), dict(W=w, D=depth), "", bench
    yield "event", source("storage/event"), {}, "", check_channels.testbench("EventBridge", 1, 1)


def clocks():
    for edge in ("rising", "falling"):
        yield edge, check_edges.edge_bench(edge)
    for mode in ("low", "high"):
        yield mode, check_edges.latch_bench(mode)
    yield "phases", check_edges.PHASES_TB
    yield "level", check_clocks.TB


def bench_replay(work, bench):
    (work / "tb.sv").write_text(bench)
    check.run_tb(work)


def verify(work, target):
    # Keep the current replay key on every failure, including tool timeouts.
    counts = Counter()
    job = "common"
    try:
        for circuit, params, vectors in cases():
            for variant in VARIANTS:
                job = f"{circuit}/{variant} {params}"
                d = compile_source(source(f"{circuit}/{variant}"), params)
                if d.variant != variant:
                    raise ValueError(f"expected {variant}, got {d.variant}")
                netlist(work, d.name, d.rtl(target=target), target)
                check.simulate(work, d, vectors)
                (work / "reference.sv").write_text(d.rtl())
                equivalent(work, d.name)
                counts["equiv"] += 1
                mapped_equivalent(work, d)
                counts["mapped"] += 1
                counts["vectors"] += len(vectors)
        job = "bad grant"
        negative_control(work, target)
        job = "bad reset and increment"
        reject_bad_state(work, target)
        print(f"{target}: {counts['equiv']} equivalent; {counts['mapped']} mapped proofs; "
              f"{counts['vectors']} samples; bad grant, reset and increment rejected",
              flush=True)

        for w in (1, 2, 8, 33, 65):
            job = f"nested widths W={w}"
            d = compile_source(verilog_probes.SIZING, {"W": w})
            netlist(work, d.name, d.rtl(target=target), target)
            samples = list(verilog_probes.vectors(w))
            check.simulate(work, d, samples)
            counts["sizing"] += len(samples)

        for mode, bench in clocks():
            job = f"clocks/{mode}"
            d = compile_source(source(job))
            netlist(work, d.name, d.rtl(target=target), target)
            bench_replay(work, bench)
            counts["clocks"] += 1
        job = "clocks/both"
        dual = compile_source(source(job))
        try:
            dual.rtl(target=target)
        except ValueError as exc:
            if "E_TARGET" not in str(exc):
                raise
        else:
            raise AssertionError("dual-edge synthesis accepted")

        job = "64 instances"
        b = Project().build({"top": check_instances.bank(), "counter": source("counter/next")}, "Bank")
        modules = netlist(work, b.top, b.rtl(target=target), target)
        instances = Counter(c["type"] for c in modules[b.top]["cells"].values() if c["type"] in modules)
        if instances != check_instances.EXPECTED:
            raise ValueError(f"unexpected definitions {instances}")
        bench_replay(work, check_instances.testbench())
        counts["instances"] = sum(instances.values())

        for case, text, params, mode, bench in storage():
            job = f"{case} {params} {mode}"
            d = compile_source(text, params)
            shape = (params["D"], params["W"]) if params else None
            netlist(work, d.name, d.rtl(target=target), target, shape=shape)
            if case == "fifo":
                check.simulate(work, d, bench)
            else:
                bench_replay(work, bench)
            counts[case] += 1
    except (OSError, ValueError, RuntimeError, TimeoutExpired, AssertionError) as exc:
        raise SystemExit(f"{target} {job}: {exc}") from exc
    expected = dict(equiv=108, mapped=108, vectors=11238, sizing=190, clocks=6, instances=64,
                    ram=45, fifo=21, async_fifo=9, event=1)
    if counts != expected:
        raise SystemExit(f"{target} incomplete: {counts} expected {expected}")
    print(f"{target} replay passed: {dict(counts)}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", choices=INTERMEDIATE)
    target = parser.parse_args().target
    for kind in (target,) if target else INTERMEDIATE:
        with TemporaryDirectory() as tmp:
            verify(Path(tmp), kind)


if __name__ == "__main__":
    main()
