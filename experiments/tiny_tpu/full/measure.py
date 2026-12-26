"""Measure cold TinyTpu CLI processes and count the original, unoptimized graph.

Timing includes GNU time, startup, parsing, checks and output transport. Python
verification runs outside the timer. Nothing here flushes the OS page cache.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import platform
from tempfile import TemporaryDirectory

from ...interconnect.measure import cold
from ...stage6a.oracle import _check
from ...stage7a.runner import check_hierarchy
from ...stage7d.interactive import percentiles
from ...stage7d.measure import digest, version
from ...syntax.verify_rtl import ROOT
from ..replay import TARGETS
from .hardware import CHILDREN, TOP, WIDTHS
from .oracle import vectors
from .project import project

REFERENCE = ROOT / "docs" / "measurements" / "n2.json"
ORDER = ("signature", "ir", *TARGETS, "netmap", "events")


def inventory(signature, ir, mapping, case):
    """Enumerate hierarchy independently. Count word references per instance."""
    units = ir["definitions"]
    for artifact in (ir, mapping):
        if artifact["top"] != TOP:
            raise ValueError("unexpected root")
        check_hierarchy(artifact["definitions"], CHILDREN)
    paths = {}
    pending = [(TOP, TOP)]
    while pending:
        path, name = pending.pop()
        paths[path] = name
        pending.extend((f"{path}.{child}", symbol) for child, symbol in CHILDREN[name].items())
    if (paths != mapping["paths"] or len(paths) != case["mapping"]["paths"]
            or signature != units[TOP]["signature"]):
        raise ValueError("wrong instance expansion or top signature")

    for name, unit in units.items():
        mapped = mapping["definitions"][name]
        if (mapped["source"] != unit["source"] or unit["source"] != name + ".xdl"
                or mapped["signals"].keys() != unit["signals"].keys() or unit["latch"]):
            raise ValueError(f"unexpected source, signals or latch in {name}")
        for pin, signal in unit["signals"].items():
            link = mapped["signals"][pin]
            role = {"wire": "let", "register": "reg"}.get(signal["role"], signal["role"])
            if (link["role"] != role or link["domain"] != signal["domain"]
                    or link["msb"] - link["lsb"] + 1 != signal["width"]):
                raise ValueError(f"{name}.{pin}: IR differs from accepted netmap")
        widths = sorted(s["width"] for s in unit["signals"].values() if s["role"] == "register")
        if widths != WIDTHS.get(name, []):
            raise ValueError(f"unexpected state in {name}")
        if name == "Mul8":
            if unit["domains"]:
                raise ValueError("unexpected clock on multiplier")
            continue
        domain, = unit["domains"].values()
        reset = domain["reset"]
        if ((domain["clock"], domain["edge"], reset["signal"], reset["mode"], reset["active_high"])
                != ("clk", "rising", "rst_n", "async", False)):
            raise ValueError(f"unexpected domain in {name}")
        for child, call in unit.get("instances", {}).items():
            expected = {} if call["definition"] == "Mul8" else dict(clk="clk", rst_n="rst_n")
            if call["controls"] != expected:
                raise ValueError(f"unexpected control binding on {name}.{child}")
    timing = mapping["timing"]
    if (timing["clocks"] or timing["unconstrained_clocks"] != ["clk"]
            or timing["sta"] != "not_run" or timing["clock_bindings"]):
        raise ValueError("expected a single unconstrained root clock, no STA")

    nodes = signals = registers = bits = expanded = 0
    fanout = Counter()
    for path, name in paths.items():
        unit = units[name]
        nodes += len(unit["nodes"])
        fanout.update(f"{path}.{n['signal']}" for n in unit["nodes"] if n["op"] == "ref")
        for pin, signal in unit["signals"].items():
            signals += 1
            if signal["role"] == "register":
                registers += 1
                bits += signal["width"]
            # Simulation omits caller aliases and directly bound child controls.
            if signal["role"] != "instance_output" and (path == TOP or pin not in ("clk", "rst_n")):
                expanded += 1
    if any(case["hardware"][k]["raw"]["state_bits"] != bits for k in TARGETS):
        raise ValueError("register bit count differs from read-back hardware")
    refs = max(fanout.values())
    return dict(children=len(paths)-1, depth=max(p.count(".") for p in paths),
                path_bytes=sum(len(p.encode()) for p in paths if p != TOP),
                copies=dict(Counter(paths.values())), files=len(mapping["sources"]),
                definitions=len({u["module"] for u in units.values()}), specializations=len(units),
                nodes=nodes, signals=signals, simulation_signals=expanded,
                registers=registers, register_bits=bits, memory_bits=0,
                max_ref_fanout=refs, sources_at_max=sorted(k for k in fanout if fanout[k] == refs),
                clock_domains=1, clocked_children=sum(n != "Mul8" for n in paths.values())-1,
                timing_constraints=0, unconstrained_io=len(timing["unconstrained_io"]), sta=timing["sta"])


def measure(work, binary, reference, rounds):
    command = project(work, binary)
    case = reference["cases"][TOP]
    sources = {name + ".xdl": digest(work / (name + ".xdl")) for name in CHILDREN}
    rows = list(vectors())
    events = work / "events.jsonl"
    events.write_text("".join(json.dumps(row, separators=(",", ":")) + "\n" for row in rows))
    if (sources != case["mapping"]["sources"] or digest(events) != case["interpreter"]["vectors_sha256"]
            or len(rows) != case["events"] or case["interpreter"]["matched"] != 1740):
        raise ValueError("sources or vectors differ from the accepted N2 run")
    expected = {k: case["hardware"][k]["sha256"] for k in TARGETS}
    expected.update(netmap=case["mapping"]["sha256"], events=case["interpreter"]["trace_sha256"])
    samples, artifacts = {}, {}
    for i in range(rounds):
        # Rotate the first command each round. Each invocation starts a new process.
        start = i % len(ORDER)
        for kind in ORDER[start:] + ORDER[:start]:
            args = ["--events", events.name, "--batch-size", "7"] if kind == "events" else ["--emit", kind]
            data, stats = cold(work, [*command, *args])
            # Signature and IR are not separately hashed by N2. Check them against
            # the accepted netmap below and against their first digest thereafter.
            if expected.setdefault(kind, stats["sha256"]) != stats["sha256"]:
                raise ValueError(f"round {i+1}: {kind} output changed")
            if not i:
                samples[kind] = dict(sha256=stats["sha256"], bytes=len(data), ns=[], peak_kib=[])
                if kind in ("signature", "ir", "netmap"):
                    artifacts[kind] = json.loads(data)
                if kind == "events":
                    *lines, summary = data.splitlines()
                    _check(summary, dict(status="ok", engine="interpreter", events=1740, checked=1740), kind)
                    for j, (line, row) in enumerate(zip(lines, rows, strict=True), 1):
                        _check(line, dict(event=j, after=row["expect"]), f"event {j}")
            for key in ("ns", "peak_kib"):
                samples[kind][key].append(stats[key])
    mapping = artifacts["netmap"]
    if (mapping["sources"] != sources
            or any(mapping["outputs"][k]["sha256"] != expected[k] for k in TARGETS)):
        raise ValueError("stale source or output mapping")
    counts = inventory(artifacts["signature"], artifacts["ir"], mapping, case)
    return dict(counts=counts, sources=sources, vectors_sha256=digest(events), events=len(rows),
                workload=reference["workload"], batch_size=7, order=ORDER, rounds=rounds, cold=samples)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--reference", type=Path, default=REFERENCE, help="complete N2 acceptance report")
    parser.add_argument("--rounds", type=int, default=11)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    binary = args.compiler.resolve(strict=True)
    if args.rounds < 1 or (args.json and args.json.resolve() in (binary, args.reference.resolve())):
        parser.error("choose positive rounds and a separate output path")
    identity, baseline = digest(binary), digest(args.reference)
    reference = json.loads(args.reference.read_text())
    with TemporaryDirectory() as tmp:
        result = measure(Path(tmp), binary, reference, args.rounds)
    if identity != digest(binary) or baseline != digest(args.reference):
        raise ValueError("compiler or reference changed during measurement")
    cpu = next(line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
               if line.startswith("model name"))
    result.update(compiler=identity, compiler_version=version(binary, "--version"),
                  reference_sha256=baseline, same_binary=identity == reference["compiler"],
                  cpu=cpu, kernel=platform.release(), python=platform.python_version(),
                  timer=version("/usr/bin/time", "--version"))
    print(result["counts"])
    for kind, row in result["cold"].items():
        print(kind, "bytes", row["bytes"], "P50/P95 ns", *percentiles(row["ns"]),
              "max RSS KiB", max(row["peak_kib"]))
    if args.json:
        args.json.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
