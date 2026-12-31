"""Replay the frozen split/reassembly holdout with unchanged second-round tools."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...baselines import measure, runner
from ...round2.elastic.trial import footprint, metrics
from ...round2.monitor import runner as monitor
from ...stage7d.measure import digest, version
from . import adapt, events, oracle


def monitor_test(binary, rows, *, source_root=runner.ROOT):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        cmd = runner.project(work, binary, oracle, source_root=source_root)
        path = work / "Batch.xum"
        original = path.read_text()
        expected = events.decode(rows)
        actual = monitor.trace(work, cmd, rows, oracle.OUTPUTS)
        events.check.pins(actual, rows)
        audited = oracle.audit(actual)
        decoded = events.decode(actual)
        sticky = monitor.failure(events.check.named, events.STICKY, decoded, expected)
        if sticky != dict(rule="completed", key=[9, "after", "done", 1, 0]):
            raise ValueError(f"sticky diagnostic changed: {sticky}")
        pulse = events.check.named(events.PULSE, decoded, expected)
        faults = {}
        for name, (_, old, new, first) in oracle.FAULTS.items():
            path.write_text(runner.edit(original, old, new))
            try:
                changed = monitor.trace(work, cmd, rows, oracle.OUTPUTS)
            finally:
                path.write_text(original)
            pins = monitor.failure(events.check.pins, changed, rows)
            named = monitor.failure(events.check.named, events.PULSE, events.decode(changed), expected)
            if not pins or pins["key"] != list(first):
                raise ValueError(f"{name}: pin mismatch {pins}")
            key = {"permit": [2, "after", "part_ready", 0, 1],
                   "ghost": [2, "before", "done", 0, 1], "leak": None}.get(name, list(first))
            if (named and named["key"]) != key:
                raise ValueError(f"{name}: different detection {named}")
            faults[name] = dict(pins=pins, pulse=named)
        if digest(path) != digest(source_root / oracle.SOURCES[0]):
            raise ValueError("monitor changed the design")
        return dict(prefix=audited, direct=sticky, pulse=pulse, faults=faults)


def hardware(work, cmd, spec, case):
    outputs = {t: runner.success(runner.invoke(work, cmd, "--emit", t)) for t in runner.FORMATS}
    locations = runner.mapping(work, cmd, spec, outputs)
    if locations["state_bits"] != 54:
        raise ValueError("changed state size")
    mapped = measure.emit(work, cmd, "netmap")
    counts = measure.inventory(measure.emit(work, cmd, "ir"), mapped,
                               {p.name: p.read_text() for p in spec.SOURCES}, spec.GRAPH)
    calls = {}
    for name, target in spec.GRAPH["Batch"].items():
        call = mapped["definitions"]["Batch"]["instances"][name]
        unit = mapped["definitions"][target]
        calls[name] = dict(line=call["source"]["line"], target=target, file=unit["source"],
                           implementation=unit["at"]["line"])
    result = {}
    for kind, text in outputs.items():
        stats = runner.hardware(work, spec, case, kind, text, None, 54)
        circuit = json.loads((work / "mapped.json").read_text())["modules"]["Batch"]
        stats.update(metrics(circuit))
        if stats["flops"] != 54 or stats["cells"] != 54 + stats["combinational"] + stats["metadata"]:
            raise ValueError(f"{kind}: changed state or unclassified cells")
        result[kind] = stats
    return dict(mapping=locations, counts=counts, calls=calls, hardware=result)


def check(mode, binaries, rows, quick):
    with TemporaryDirectory() as src, TemporaryDirectory() as dst:
        spec = adapt.version(Path(src), mode)
        case = runner.interface(spec, rows)
        result = runner.execute(spec, case, binaries, True)
        work = Path(dst)
        cmd = runner.project(work, binaries["interpreter"], spec)
        result["source"] = footprint(work, spec, "Batch", adapt.ORIGINAL.read_bytes().splitlines())
        if not quick:
            result.update(hardware(work, cmd, spec, case))
        result["faults"] = {key: runner.execute(spec, case, binaries, quick, key)
                            for key in spec.FAULTS}
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--orc", type=Path)
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--json", type=Path)
    parser.add_argument("--cost", type=Path)
    args = parser.parse_args()
    binaries = dict(interpreter=args.compiler.resolve(strict=True))
    if args.orc:
        binaries["orc"] = args.orc.resolve(strict=True)
    files = [p.resolve() for p in (args.json, args.cost) if p]
    if set(files).intersection(binaries.values()) or len(set(files)) != len(files):
        parser.error("report paths must differ from each other and the executables")
    stamps = {k: digest(p) for k, p in binaries.items()}
    tools = dict(xumi=version(binaries["interpreter"], "--version"))
    if not args.quick:
        tools.update(yosys=version("yosys", "-V"), iverilog=version("iverilog", "-V"),
                     vvp=version("vvp", "-V"))
    rows, coverage = adapt.suite()
    observed = monitor_test(binaries["interpreter"], rows)
    if coverage != observed["prefix"]:
        raise ValueError("observed prefix differs")
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        futures = {m: pool.submit(check, m, binaries, rows, args.quick) for m in adapt.MODES}
        modes = {m: task.result() for m, task in futures.items()}
    report = dict(quick=args.quick, binaries=stamps, tools=tools, samples=len(rows),
                  monitor=observed, versions=modes)
    if stamps != {k: digest(p) for k, p in binaries.items()}:
        raise ValueError("compiler changed")
    if args.json:
        args.json.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")
    print(f"{len(rows)} samples, {len(modes)} versions, {len(oracle.FAULTS)} faults each")
    print(coverage, observed["pulse"]["progress"])
    if args.cost:
        from .cost import measure_all
        costs = measure_all(binaries["interpreter"], rows, args.quick)
        args.cost.write_text(json.dumps(costs, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    main()
