"""Replay both edits including the original compile failures and negative controls."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from ...baselines.runner import check_fault
from ...stage6a.oracle import vectors_text, verify_trace
from ...stage7a.runner import check_hierarchy, check_ports, invoke, success
from ...stage13.cases import Case
from ...stage13.hardware import logic
from ...stage30a.net import TARGETS, synth
from ...syntax.check import simulate
from ...syntax.verify_rtl import write_dut
from .. import HERE
from .cases import CASES, vectors

EDIT = HERE / "edit"
ARMS = {
    "direct": (HERE / "priority/direct.xum", "both", "load_and_unload"),
    "record": (HERE / "slot.xum", "send", "send_data"),
}


def check_repair(compiler, arm):
    folder = EDIT / arm
    _, keyword, replacement = ARMS[arm]
    first = invoke(folder, [compiler, "first.xum"], "--emit", "ir")
    # The archived diagnostic predates the filename change and the inline help command.
    hint = " See 'xumi explain E_NAME'."
    if not first.stderr.startswith("first.xum:") or hint not in first.stderr:
        raise ValueError(f"{arm}: expected current source and help command: {first.stderr}")
    observed = first.stderr.replace("first.xum:", "first.xdl:", 1).replace(hint, "", 1)
    if first.returncode != 1 or first.stdout or observed != (folder / "first.log").read_text():
        raise ValueError(f"{arm}: first diagnostic changed: {first.stderr}")
    fixed = re.sub(rf"\b{keyword}\b", replacement, (folder / "first.xum").read_text())
    if fixed != (folder / "final.xum").read_text():
        raise ValueError(f"{arm}: repair is not a local rename")


def design(n, w, edited):
    rows = [(r["inputs"], r["expect"], r.get("before", r["expect"]))
            for r in vectors(n, w, edited=edited)]
    return Case("slot" if n == 1 else "pipeline", dict(W=w) if n == 1 else dict(N=n, W=w),
                dict(clk=1, rst=1, flush=1, stop=n, src_data=w, src_valid=1, dst_ready=1),
                dict(src_ready=1, dst_data=w, dst_valid=1), rows, n * (w + 1))


def hardware(work, case, graph, target, code):
    work.mkdir()
    if target in ("v", "sv"):
        write_dut(work, code, target)
    else:
        (work / "dut.il").write_text(code)
    mapped = synth(work, target, case.name, legacy=True)
    raw = json.loads((work / "raw.json").read_text())["modules"]
    check_hierarchy(raw, graph, netlist=True)
    check_ports(raw[case.name], case.inputs, case.outputs)
    check_ports(mapped, case.inputs, case.outputs)
    if target in ("gates", "rtlil"):
        write_dut(work, (work / "raw.v").read_text(), "v")
        target = "v"
    simulate(work, case, case.vectors, target, simulation_timeout=150)
    write_dut(work, (work / "mapped.v").read_text(), "v")
    simulate(work, case, case.vectors, "v", simulation_timeout=150)
    cost = logic(mapped)
    if cost["flops"] != case.state_bits:
        raise ValueError(f"{case.key}: expected {case.state_bits} flops, got {cost}")
    return cost


def replay(work, compiler, n, w, pool):
    old, edited = design(n, w, False), design(n, w, True)
    sample = next(i for i, (x, y) in enumerate(zip(old.vectors, edited.vectors), 1) if x != y)
    fault = (sample, "after", "dst_data", edited.vectors[sample-1][1]["dst_data"],
             old.vectors[sample-1][1]["dst_data"])
    report = dict(samples=len(old.vectors), old_first_difference=fault)
    cmd = [compiler, old.name + ".xum", "-P", f"W={w}"]
    graph = {"slot": {}}
    if n > 1:
        (work / "pipeline.xum").write_bytes((HERE / "pipeline.xum").read_bytes())
        cmd.extend(("--lib", "slot.xum", "-P", f"N={n}"))
        leaf = f"slot$W${w}"
        graph = {"pipeline": {f"u$gen${i}": leaf for i in range(n)}, leaf: {}}
    pending = []
    for arm, (template, _, _) in ARMS.items():
        costs = report[arm] = {}
        for version, source, case in (("old", template, old), ("final", EDIT / arm / "final.xum", edited)):
            (work / "slot.xum").write_bytes(source.read_bytes())
            (work / "stim.jsonl").write_text(vectors_text(case))
            verify_trace(case, success(invoke(work, cmd, "--sim", "stim.jsonl")))
            if version == "old":
                (work / "stim.jsonl").write_text(vectors_text(edited))
                check_fault(invoke(work, cmd, "--sim", "stim.jsonl"), cmd, edited, fault)
            costs[version] = {}
            for target in TARGETS:
                code = success(invoke(work, cmd, "--emit", target))
                folder = work / f"{arm}-{version}-{target}"
                future = pool.submit(hardware, folder, case, graph, target, code)
                pending.append((costs[version], target, future))
    for results, target, future in pending:
        results[target] = future.result()
    return old.key, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    compiler = parser.parse_args().compiler.resolve()
    for arm in ARMS:
        check_repair(compiler, arm)
    results = {}
    for n, w in CASES:
        with TemporaryDirectory(prefix="xumi-slot-") as tmp, ThreadPoolExecutor(8) as pool:
            key, report = replay(Path(tmp), compiler, n, w, pool)
            results[key] = report
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
