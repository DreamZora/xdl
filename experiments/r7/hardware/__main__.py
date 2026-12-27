"""Replay WordCache directly and after Yosys, including first-failure probes."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from types import SimpleNamespace

from ... import r7
from ...axi_lite.replay import simulation
from ...baselines import runner
from ...r5.hardware.paths import longest
from ...round2.enable.check import logic
from ...stage6a.oracle import vectors_text
from ...stage7a.runner import invoke, success
from ...stage7d.measure import digest, version
from ..__main__ import suite

FAULTS = {
    "fetch": ("WordCache.xdl", "drive m_fetch = offering & code", "drive m_fetch = 0",
              (2, "after", "m_fetch", 1, 0)),
    "error": ("WordCache.xdl", "drive rsp_error = (phase == REPLY) & failed", "drive rsp_error = 0",
              (72, "after", "rsp_error", 1, 0)),
    "writeback": ("WordCache.xdl", "writeback ? old_data : payload", "writeback ? 0 : payload",
                  (235, "after", "m_req_data", 123, 0)),
}


def payload(top):
    flops = {q for c in top["cells"].values() if "DFF" in c["type"] for q in c["connections"]["Q"]}
    seen = set()
    for unit in ("i0", "i1", "d0", "d1"):
        for slot in range(4):
            name = f"{unit}.word{slot}"
            bits = set(top["netnames"][name]["bits"])
            if len(bits) != 32 or bits & seen or not bits <= flops:
                raise ValueError(f"{name}: missing or shared payload flops")
            seen.update(bits)
    return len(seen)


def summarize(top, stats):
    gates = logic(top["cells"].values())
    path = longest(top)
    if (sum(path["gates"].values()) != gates["depth"]
            or stats["cells"] != stats["flops"] + gates["combinational"] + gates["metadata"]):
        raise ValueError("mapped cost or depth disagreement")
    return dict(**stats, **gates, path=path, payload_bits=payload(top))


def tools(engines):
    return dict(binaries={k: digest(path) for k, path in engines.items()},
                versions={k: version(path, "--version") for k, path in engines.items()},
                yosys=version("yosys", "-V"), iverilog=version("iverilog", "-V"), vvp=version("vvp", "-V"))


def replay(engines):
    case, groups = suite()
    vectors = vectors_text(case)
    stats = dict(groups=groups, vectors_sha256=sha256(vectors.encode()).hexdigest(),
                 tools=tools(engines), hardware={}, faults={})
    cost = dict(sim={}, export={}, hardware={}, faults={})
    with TemporaryDirectory(prefix="xdl-r7-hw-") as tmp:
        work = Path(tmp)
        command = runner.project(work, engines["interpreter"], r7)
        (work / "vectors.jsonl").write_text(vectors)
        outputs = {}
        for engine, binary in engines.items():
            start = perf_counter_ns()
            simulation(work, [binary, *command[1:]], engine, case.vectors)
            cost["sim"][engine] = perf_counter_ns() - start
            print(engine, len(case.vectors), "samples", flush=True)
        for target in runner.FORMATS:
            start = perf_counter_ns()
            outputs[target] = success(invoke(work, command, "--emit", target))
            cost["export"][target] = perf_counter_ns() - start
        mapping = stats["mapping"] = runner.mapping(work, command, r7, outputs)
        if (mapping["children"], mapping["registers"], mapping["state_bits"]) != (4, 41, 835):
            raise ValueError("changed line or raw register inventory")
        for target, design in outputs.items():
            start = perf_counter_ns()
            result = runner.hardware(work, r7, case, target, design, None, mapping["state_bits"])
            cost["hardware"][target] = perf_counter_ns() - start
            top = json.loads((work / "mapped.json").read_bytes())["modules"][case.name]
            stats["hardware"][target] = summarize(top, result)
            print(target, "raw + mapped", result["flops"], "FF", flush=True)

    spec = SimpleNamespace(SOURCES=r7.SOURCES, GRAPH=r7.GRAPH, FAULTS=FAULTS)
    for name in FAULTS:
        start = perf_counter_ns()
        record = runner.execute(spec, case, engines, False, name)
        cost["faults"][name] = perf_counter_ns() - start
        stats["faults"][name] = record
        print(name, "caught", record["first_difference"], flush=True)
    if (stats["tools"] != tools(engines)
            or mapping["sources"] != {Path(p).name: digest(runner.ROOT / p) for p in r7.SOURCES}):
        raise ValueError("binary or source changed during run")
    return dict(**stats, elapsed_ns=cost)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xdl"))
    cli.add_argument("--orc", type=Path, required=True)
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    engines = {"interpreter": args.compiler.resolve(strict=True), "orc": args.orc.resolve(strict=True)}
    if args.json and args.json.resolve() in {*engines.values(), *(runner.ROOT / p for p in r7.SOURCES)}:
        cli.error("choose a separate report path")
    result = replay(engines)
    if args.json:
        args.json.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
