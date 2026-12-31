"""Replay a fixed single-ID copy schedule on Xumi engines and synthesized hardware."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...axi_lite.replay import simulation
from ...baselines import runner
from ...r5.hardware.paths import longest
from ...round2.enable.check import logic
from ...stage6a.oracle import vectors_text
from ...stage7a.runner import invoke, success
from ...stage7d.measure import digest, version
from .. import single
from ..protocol import check
from ..protocol.task import check as tasks
from .target import observe


def suite():
    traces = single.cases() | single.malformed()
    lengths = {name: len(group) for name, group in traces.items()}
    return runner.interface(single, [row for group in traces.values() for row in group]), lengths


def audit(trace, lengths):
    """Malformed peer responses have their own negative protocol verdicts."""
    groups, invalid = {}, {}
    start = accepted = 0
    for name, count in lengths.items():
        group = trace[start:start+count]
        if len(group) != count:
            raise ValueError(f"missing samples in {name}")
        groups[name] = dict(samples=count, **observe(group))
        if name in ("bid", "rid", "early", "missing"):
            pin = name if name in ("bid", "rid") else "rlast"
            try:
                check(group)
            except ValueError as exc:
                if f" {pin}:" not in str(exc):
                    raise
                invalid[name] = str(exc)
            else:
                raise ValueError(f"peer violation accepted in {name}")
        else:
            if invalid:
                raise ValueError("peer violations must run last")
            accepted += count
        start += count
    if start != len(trace):
        raise ValueError("extra samples")
    return dict(groups=groups, rejected_peers=invalid, tasks=tasks(trace[:accepted]))


def structure(top, stats):
    from ..concurrent.hardware import output_cones

    state = output_cones(top, 1)
    words = set()
    for i in range(4):
        bits = set(top["netnames"][f"word{i}"]["bits"])
        if len(bits) != 32 or not bits <= state or words & bits:
            raise ValueError(f"word{i}: missing or aliased read buffer state")
        words.update(bits)
    gates = logic(top["cells"].values())
    path = longest(top)
    if (len(state) != stats["flops"] or sum(path["gates"].values()) != gates["depth"]
            or stats["cells"] != len(state) + gates["combinational"] + gates["metadata"]):
        raise ValueError("mapped resources do not match flattened netlist")
    return dict(**stats, **gates, path=path, buffer_bits=len(words), input_output_paths=0)


def replay(engines, quick):
    case, lengths = suite()
    text = vectors_text(case)
    coverage = audit(case.vectors, lengths)
    with TemporaryDirectory(prefix="xumi-dma-single-") as temp:
        work = Path(temp)
        command = runner.project(work, engines["interpreter"], single)
        sources = {Path(s).name: digest(work/Path(s).name) for s in single.SOURCES}
        result = dict(coverage=coverage, samples=len(case.vectors), sources=sources,
                      vectors_sha256=sha256(text.encode()).hexdigest())
        (work/"vectors.jsonl").write_text(text)
        for engine, binary in engines.items():
            observed = simulation(work, [binary, *command[1:]], engine, case.vectors)
            if audit(observed, lengths) != coverage:
                raise ValueError(f"{engine} endpoint or task audit mismatch")
            print(case.name, engine, len(observed), "samples", flush=True)
        if quick:
            return result
        outputs = {t: success(invoke(work, command, "--emit", t)) for t in runner.FORMATS}
        mapping = runner.mapping(work, command, single, outputs)
        if mapping["sources"] != sources or (mapping["registers"], mapping["state_bits"]) != (19, 272):
            raise ValueError("source or state inventory mismatch")
        hardware = {}
        for target, design in outputs.items():
            stats = runner.hardware(work, single, case, target, design, None, mapping["state_bits"])
            top = json.loads((work/"mapped.json").read_bytes())["modules"][case.name]
            hardware[target] = structure(top, stats)
            print(case.name, target, "raw + synthesized", stats["flops"], "FF", flush=True)
        return dict(**result, mapping=mapping, hardware=hardware)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--orc", type=Path)
    parser.add_argument("--quick", action="store_true", help="skip hardware and source maps")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    engines = {"interpreter": args.compiler.resolve(strict=True)}
    if args.orc:
        engines["orc"] = args.orc.resolve(strict=True)
    sources = [runner.ROOT/s for s in single.SOURCES]
    if args.json and args.json.resolve() in [*engines.values(), *sources]:
        parser.error("choose a separate report path")
    hashes = {k: digest(v) for k, v in engines.items()}
    tools = [version(args.compiler, "--version")]
    if not args.quick:
        tools.extend((version("yosys", "-V"), version("iverilog", "-V"), version("vvp", "-V")))
    result = replay(engines, args.quick)
    if (hashes != {k: digest(v) for k, v in engines.items()}
            or result["sources"] != {p.name: digest(p) for p in sources}):
        raise ValueError("compiler or source changed during replay")
    if args.json:
        result.update(engines=hashes, tools=tools)
        args.json.write_text(json.dumps(result, sort_keys=True, indent=2)+"\n")


if __name__ == "__main__":
    main()
