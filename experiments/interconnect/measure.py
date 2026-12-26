"""Measure the S bank projects, including cold CLI work and checked V1 reuse.

Each cold number covers a fresh process including GNU time and output transport.
Signature includes parsing and elaboration. First response includes engine startup
and the entire prefix ending at the first completed upstream transaction. Neither
isolates a compiler pass or LLVM compilation. This is a capacity run, not a ranking.
"""
import argparse
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import signal
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from types import SimpleNamespace

from ..stage6a.oracle import _check, _samples, vectors_text
from ..stage7a.runner import check_hierarchy
from ..stage7d.edits import launch
from ..stage7d.measure import digest, run, version
from ..stage7d.orc_feedback import exchange, request, stop
from .banks import suite
from .generate import materialize


def bank_graph(count):
    grant = "BusGrant$MODE$1"
    return {
        "BankFabric": dict(fabric="Fabric", **{f"b{i}": "Bank" for i in range(count)}),
        "Fabric": dict(box0="AxiInbox", box1="AxiInbox", arb=grant),
        "Bank": dict(device="AxiDevice"), "AxiInbox": {}, "AxiDevice": {}, grant: {},
    }


def inventory(ir, mapping, timing, top, expected, children, combinational):
    """Enumerate paths without using the compiler's path index or generator."""
    defs = ir["definitions"]
    for output in (ir, mapping):
        if output["top"] != top:
            raise ValueError(f"unexpected top {output['top']}")
        check_hierarchy(output["definitions"], expected)
    paths = {}
    pending = [(top, top)]
    while pending:
        path, symbol = pending.pop()
        paths[path] = symbol
        pending.extend((f"{path}.{child}", module) for child, module in expected[symbol].items())
    if paths != mapping["paths"] or len(paths) != children + 1:
        raise ValueError("wrong expanded paths")
    clocked = {p: name for p, name in paths.items() if p != top and name not in combinational}
    bindings = timing["clock_bindings"]
    clock, = timing["clocks"]
    if (clock["port"] != "clk" or clock["period_ns"] != "10" or timing["sta"] != "not_run"
            or len(bindings) != len(clocked)):
        raise ValueError("wrong L0 clock")
    bound = {p["instance"]: p["definition"] for p in bindings}
    if (bound != clocked
            or any(p["root_port"] != "clk" or p["port"] != "clk" for p in bindings)):
        raise ValueError("incomplete binding of the system clock")
    for symbol, unit in defs.items():
        if symbol in combinational:
            if unit["domains"] or unit["latch"]:
                raise ValueError(f"unexpected clock or latch in {symbol}")
            continue
        domain, = unit["domains"].values()
        if (domain["clock"] != "clk" or domain["edge"] != "rising"
                or domain["reset"]["signal"] != "rst" or domain["reset"]["mode"] != "sync"
                or not domain["reset"]["active_high"]):
            raise ValueError(f"unexpected domain in {unit['module']}")

    nodes = signals = registers = bits = expanded = 0
    fanout = Counter()
    for path, name in paths.items():
        unit = defs[name]
        # Count word references, before optimization, separately from the
        # clock/reset distribution. Child control ports and caller aliases
        # of instance outputs disappear in the flattened simulation graph.
        nodes += len(unit["nodes"])
        fanout.update(f"{path}.{n['signal']}" for n in unit["nodes"] if n["op"] == "ref")
        for pin, signal in unit["signals"].items():
            signals += 1
            if signal["role"] == "register":
                registers += 1
                bits += signal["width"]
            if signal["role"] != "instance_output" and (path == top or pin not in ("clk", "rst")):
                expanded += 1
    (source, refs), = fanout.most_common(1)
    return dict(children=len(paths)-1, depth=max(p.count(".") for p in paths),
                path_bytes=sum(len(p.encode()) for p in paths if p != top),
                files=len(mapping["sources"]), definitions=len({d["module"] for d in defs.values()}),
                specializations=len(defs), copies=dict(Counter(paths.values())),
                nodes=nodes, signals=signals, simulation_signals=expanded,
                registers=registers, register_bits=bits, memory_bits=0,
                max_ref_fanout=refs, source=source, clock_domains=1,
                timing_constraints=len(timing["clocks"]), clock_bindings=len(bindings),
                unconstrained_io=len(timing["unconstrained_io"]), sta=timing["sta"])


def cold(work, command):
    data, err, ns, peak = run(command, work)
    if err or not data or peak <= 0:
        raise ValueError(f"{command}: unexpected CLI output or RSS {peak}: {err[:200]!r}")
    return data, dict(ns=ns, peak_kib=peak, bytes=len(data), sha256=sha256(data).hexdigest())


def build(work, compiler, sources, *, top, graph, children, combinational=()):
    stats, artifacts = {}, {}
    cmd = [compiler, sources[0]]
    for lib in sources[1:]:
        cmd.extend(["--lib", lib])
    (work / "s.xdlt").write_text(f"timing for {top} {{ clock clk = 10ns }}\n")
    for kind in ("signature", "ir", "map", "sv", "v", "timing"):
        extra = ["--timing", "s.xdlt"] if kind == "timing" else []
        data, stats[kind] = cold(work, [*cmd, "--emit", kind, *extra])
        if kind in ("ir", "map", "timing"):
            artifacts[kind] = json.loads(data)
    mapping = artifacts["map"]
    if ({p: digest(work / p) for p in sources} != mapping["sources"]
            or any(stats[k]["sha256"] != mapping["outputs"][k]["sha256"] for k in ("sv", "v"))):
        raise ValueError("source or RTL hash mismatch")
    counts = inventory(artifacts["ir"], mapping, artifacts["timing"], top, graph,
                       children, combinational)
    project = dict(counts=counts, sources=mapping["sources"], cold=stats,
                   manifest_sha256=digest(work / "project.json"))
    return project, cmd[1:]


def first_error(work, command, case, pin):
    # Invert only the event pulse on the final edge of the prefix.
    rows = case.vectors.copy()
    inputs, after, before = rows[-1]
    rows[-1] = inputs, after, before | {pin: 0}
    (work / "bad.jsonl").write_text(vectors_text(SimpleNamespace(vectors=rows)))
    cmd = ["/usr/bin/time", "-q", "-f", "%M", "-o", "rss", *command, "bad.jsonl"]
    start = perf_counter_ns()
    proc = subprocess.run(cmd, cwd=work, capture_output=True, text=True, timeout=120)
    elapsed = perf_counter_ns() - start
    detail = f"E_MISMATCH: sample {len(rows)} phase=before signal={pin} expected=0 actual=1"
    lines = proc.stdout.splitlines()
    if proc.returncode != 1 or detail not in proc.stderr or len(lines) != len(rows)-1:
        raise ValueError(f"incorrect first error {proc.stderr[:300]!r}")
    _samples(case, lines)
    return dict(ns=elapsed, peak_kib=int((work / "rss").read_text()), diagnostic=detail)


def replay(work, sources, args, engines):
    rows, _ = suite(48)
    responses = [(i, ch + "valid") for i, (pins, _, pre) in enumerate(rows, 1)
                 if not pins["rst"] for ch in ("m0_b", "m0_r", "m1_b", "m1_r")
                 if pins[ch + "ready"] and pre[ch + "valid"]]
    return benchmark(work, sources, args, engines, rows, "response", responses)


def benchmark(work, sources, args, engines, rows, event, pulses):
    """Check the first transfer or retirement, then the whole trace and cached replay."""
    def timeout(*_):
        raise TimeoutError("simulation session exceeded 120 seconds")

    first, pin = pulses[0]
    report = {f"first_{event}": first, f"{event}s": len(pulses), "samples": len(rows), "engines": {}}
    for engine, binary in engines.items():
        cmd = [binary, *args, "--engine", engine, "--batch-size", "64", "--sim"]
        stats = report["engines"][engine] = {}
        for key, n in (("first", first), ("full", len(rows))):
            case = SimpleNamespace(vectors=rows[:n], sources=sources, params={})
            (work / "checked.jsonl").write_text(vectors_text(case))
            data, stats[key] = cold(work, [*cmd, "checked.jsonl"])
            lines = data.splitlines()
            if len(lines) != n + 1:
                raise ValueError(f"incomplete {engine} replay")
            _samples(case, lines[:-1])
            _check(lines[-1], dict(samples=n, checked=n, status="ok", engine=engine), engine)
            if key == "first":
                stats["first_error"] = first_error(work, cmd, case, pin)
        stats["samples_per_second"] = round(1e9 * len(rows) / stats["full"]["ns"])
        stats[f"{event}s_per_second"] = round(1e9 * len(pulses) / stats["full"]["ns"])
        # Check exact observations on the cold and then cached session plan.
        trace = b"[" + data[:-1].replace(b"\n", b",") + b"]}\n"
        process = launch(work, [binary, "--session-v1"])
        handler = signal.signal(signal.SIGALRM, timeout)
        signal.alarm(120)
        try:
            message = request(case, engine)
            stats["session_first_ns"] = exchange(process, message, trace, False)
            stats["session_reuse_ns"] = exchange(process, message, trace, True)
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, handler)
            stop(process)
    report["vector_sha256"] = digest(work / "checked.jsonl")
    return report


def environment(tools, generator):
    cpuinfo = Path("/proc/cpuinfo").read_text().splitlines()
    return dict(platform=platform.platform(), python=platform.python_version(),
                cpu=next(v.split(":", 1)[1].strip() for v in cpuinfo if v.startswith("model name")),
                generator_sha256=digest(generator),
                cpus=sorted(os.sched_getaffinity(0)), time=version("/usr/bin/time", "--version"),
                binaries={k: dict(version=version(v, "--version"), sha256=digest(v))
                          for k, v in tools.items()}, projects={})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", required=True, type=Path)
    parser.add_argument("--orc", type=Path)
    parser.add_argument("--quick", action="store_true", help="measure only the 100-instance case")
    parser.add_argument("--json", required=True, type=Path)
    args = parser.parse_args()
    tools = dict(interpreter=args.compiler.resolve(strict=True))
    if args.orc:
        tools["orc"] = args.orc.resolve(strict=True)
    report = environment(tools, Path(__file__).with_name("generate.py"))
    for count in ([48] if args.quick else [47, 48, 49]):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            top = materialize(work, f"banks{count}") + ".xdl"
            sources = [top, *sorted(p.name for p in work.glob("*.xdl") if p.name != top)]
            project, cmd = build(work, tools["interpreter"], sources, top="BankFabric",
                                 graph=bank_graph(count), children=2 * count + 4)
            if count == 48:
                project["simulation"] = replay(work, sources, cmd, tools)
            report["projects"][f"banks{count}"] = project
            print(f"{count} banks: {project['counts']['children']} child instances")
    if any(digest(v) != report["binaries"][k]["sha256"] for k, v in tools.items()):
        raise ValueError("compiler changed during measurement")
    args.json.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    main()
