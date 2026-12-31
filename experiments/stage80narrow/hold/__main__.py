"""Compare the same queue and packet protocol under three arithmetic implementations."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from ...axi_lite.replay import simulation
from ...baselines.runner import check_fault
from ...rtl_map.audit import require
from ...stage5.runner import edit
from ...stage6a.oracle import vectors_text
from ...stage7a.runner import check_hierarchy, invoke, success
from ...stage7d.measure import digest, version
from ...stage22.hardware import FORMATS, replay
from ...stage22.project import definition
from experiments.legacy_release import ROOT
from .oracle import FAULT, trace

from experiments.holdout import original

HERE = original(Path(__file__).resolve().parents[1]) / "hold"
MODES = ("explicit", "narrow", "paired", "fault")
TOP = "CreditDelta.xdl"
LIBRARY = Path("stdlib/std/numeric.xdl")
EXPLICIT = """        let negative = bit_at(balance, 8)
        let excess = negative ^ bit_at(balance, 7)
        let bound: uint[8] = negative ? 128 : 127
        let update = excess ? bound : slice(balance, 7, 0)"""
NARROW = """        inst part = Q.XNarrow[W = 9, N = 8](data_in = balance)
        let excess = part.clipped
        let update = part.saturated"""
EXTEND = """        inst restore = Q.XExtend[W = 8, E = 1](data_in = update)
        let sent = restore.sign_ext"""


def implementation(mode):
    require(mode in MODES, mode)
    text = (HERE / TOP).read_text()
    children = {}
    if mode != "explicit":
        text = "import std.numeric as Q\n\n" + edit(text, EXPLICIT, NARROW)
        children["part"] = definition("numeric", "XNarrow", W=9, N=8)
    if mode == "paired":
        text = edit(text, "        let sent = cat(bit_at(update, 7), update)", EXTEND)
        children["restore"] = definition("numeric", "XExtend", W=8, E=1)
    if mode == "fault":
        text = edit(text, "part.saturated", "part.low_bits")
    graph = {"CreditDelta": children, **{name: {} for name in children.values()}}
    return text, graph


def trial(folder, mode, programs, case):
    work = folder / mode
    work.mkdir()
    text, graph = implementation(mode)
    (work / TOP).write_text(text)
    (work / "vectors.jsonl").write_text(vectors_text(case))
    args = [TOP]
    if mode != "explicit":
        for src in (LIBRARY, Path("stdlib/std/XRoundEven.xdl"),
                    Path("stdlib/trial/XNarrow.xdl"), Path("stdlib/trial/XExtend.xdl")):
            (work / src).parent.mkdir(parents=True, exist_ok=True)
            (work / src).write_bytes((ROOT / src).read_bytes())
        args.extend(["--library", f"std.numeric={LIBRARY}"])
    cmd = [programs["interpreter"], *args]
    mapping = json.loads(success(invoke(work, cmd, "--emit", "netmap")))
    check_hierarchy(mapping["definitions"], graph)
    sources = {str(p.relative_to(work)): digest(p) for p in work.rglob("*.xdl")}
    require(mapping["sources"] == sources, f"{mode}: sources")
    result = dict(sources=sources, paths=mapping["paths"], engines={}, products={})
    fault = FAULT if mode == "fault" else None
    for engine, exe in programs.items():
        command = [exe, *args]
        if fault:
            res = invoke(work, command, "--sim", "vectors.jsonl", "--engine", engine)
            at = check_fault(res, command, case, fault)
            result["engines"][engine] = dict(first=fault, at=at)
        else:
            rows = simulation(work, command, engine, case.vectors)
            result["engines"][engine] = dict(checked=len(rows))
    for fmt in FORMATS:
        rtl = success(invoke(work, cmd, "--emit", fmt))
        tag = sha256(rtl.encode()).hexdigest()
        require(mapping["outputs"][fmt]["sha256"] == tag, f"{mode}/{fmt} output changed")
        cost = replay(work, case, graph, fmt, rtl, fault, case.state_bits)
        require(cost["flops"] == 10 and cost["ready_depth"] is None, f"{mode}/{fmt}: {cost}")
        result["products"][fmt] = dict(sha256=tag, cost=cost, checked="first" if fault else len(case.vectors))
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", required=True, type=Path)
    cli.add_argument("--orc", required=True, type=Path)
    cli.add_argument("--out", required=True, type=Path)
    args = cli.parse_args()
    programs = dict(interpreter=args.compiler.resolve(strict=True), orc=args.orc.resolve(strict=True))
    stamps = {k: digest(p) for k, p in programs.items()}
    work = args.out.resolve()
    work.mkdir(parents=True)
    case, stats = trace()
    report = dict(programs=stamps, yosys=version("yosys", "-V"), iverilog=version("iverilog", "-V"),
                  vectors=sha256(vectors_text(case).encode()).hexdigest(), counts=stats,
                  samples=len(case.vectors), cases={})
    for mode in MODES:
        report["cases"][mode] = trial(work, mode, programs, case)
        print(mode, {k: r["cost"]["combinational"] for k, r in report["cases"][mode]["products"].items()})
    require(stamps == {k: digest(p) for k, p in programs.items()}, "executables changed")
    (work / "results.json").write_text(json.dumps(report, sort_keys=True, indent=2)+"\n")


if __name__ == "__main__":
    main()
