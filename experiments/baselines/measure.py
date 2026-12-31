"""Paired edit latency, checked cold CLI output cost and expanded size on Linux."""
import argparse
from collections import Counter
from hashlib import sha256
from importlib import import_module
import json
from pathlib import Path
import platform
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from types import SimpleNamespace

from ..interconnect.edits import clean, normalized
from ..interconnect.measure import cold
from ..stage5.runner import edit
from ..stage6a.oracle import vectors_text, verify_trace
from ..stage7a.runner import check_hierarchy, invoke, success
from ..stage7d.check_session import request
from ..stage7d.edits import finish, launch
from ..stage7d.interactive import percentiles
from ..stage7d.long_session import CACHE, apply, encode
from ..stage7d.measure import digest, version
from .runner import ROOT, project

ORDER = ("sv", "v", "rtlil", "gates", "sim")


def checksum(text):
    return sha256(text.encode()).hexdigest()


def emit(work, command, target):
    return json.loads(success(invoke(work, command, "--emit", target)))


def inventory(ir, mapping, files, graph):
    """Count definitions once, and count hardware at each actual instance path."""
    top = mapping["top"]
    units = ir.get("definitions", {top: ir})
    check_hierarchy(units, graph)
    check_hierarchy(mapping["definitions"], graph)
    if mapping["sources"] != {p: checksum(text) for p, text in files.items()}:
        raise ValueError("stale sources")
    pending, paths = [(top, top)], {}
    refs = Counter()
    signals = nodes = registers = bits = 0
    while pending:
        path, name = pending.pop()
        paths[path] = name
        pending.extend((f"{path}.{child}", target) for child, target in graph[name].items())
        unit = units[name]
        nodes += len(unit["nodes"])
        signals += len(unit["signals"])
        refs.update(f"{path}.{node['signal']}" for node in unit["nodes"] if node["op"] == "ref")
        for pin in unit["signals"].values():
            if pin["role"] == "register":
                registers += 1
                bits += pin["width"]
    if paths != mapping["paths"]:
        raise ValueError("different specialization or child expansion")
    return dict(files=len(files), lines={k: len(v.splitlines()) for k, v in files.items()},
                definitions=len({d["module"] for d in units.values()}), specializations=len(units),
                children=len(paths)-1, copies=dict(Counter(paths.values())),
                depth=max(k.count(".") for k in paths), path_bytes=sum(len(k.encode()) for k in paths if k != top),
                nodes=nodes, signals=signals, registers=registers, register_bits=bits,
                max_ref_fanout=max(refs.values(), default=0))


def verify(reply, top, active, rebuilt, trace=None, mismatch=None):
    if mismatch:
        d = reply.get("diagnostic", {})
        event, primary = mismatch
        if (reply["ok"] is not False or d.get("code") != "E_MISMATCH"
                or d["instance"] != top or encode(d["event"]) != encode(event)
                or d["primary"] != primary or d["secondary"]["file"] != "short.jsonl"
                or d["secondary"]["line"] != event["index"]
                or encode(reply["trace"]) != encode(trace[:event["index"]-1])):
            raise ValueError(f"wrong fault location or prefix: {d}")
        return dict(diagnostic=d)
    if (reply["ok"] is not True or reply["top"] != top or reply["artifacts"] != {}
            or sorted(reply["rebuilt"]) != sorted(rebuilt)
            or sorted(reply["reused"]) != sorted(active - rebuilt)
            or reply["timing_rebound"] is not bool(rebuilt)
            or reply["plan_reused"] is not (trace is not None and not rebuilt)):
        raise ValueError(f"unexpected cache response for {top}: {reply.get('diagnostic') or rebuilt}")
    if (trace is None and "trace" in reply) or encode(reply.get("trace")) != encode(trace):
        raise ValueError("unexpected, truncated or stale trace")
    return {k: reply[k] for k in CACHE}


def affected(graph, module):
    changed = {name for name in graph if name.split("$")[0] == module}
    if not changed:
        raise ValueError(f"unused fault source: {module}")
    while True:
        parents = {p for p, calls in graph.items() if changed.intersection(calls.values())}
        if not (parents - changed):
            return changed
        changed.update(parents)


def paired(work, command, spec, files, rows, rounds, warm):
    name, (path, before, after, diff) = next(iter(spec.FAULTS.items()))
    index, phase, output, expected, actual = diff
    prefix = rows[:max(32, index)]
    sample = prefix[index-1]
    if (phase not in ("before", "after") or expected == actual
            or sample[2 if phase == "before" else 1][output] != expected):
        raise ValueError(f"invalid first difference: {diff}")
    event = dict(kind="sample", index=index, inputs=sample[0], phase=phase,
                 signal=output, expected=expected, actual=actual)
    count = len(prefix)
    original = files | {"short.jsonl": vectors_text(SimpleNamespace(vectors=prefix))}
    broken = original | {path: edit(files[path], before, after)}
    apply(work, files, broken)
    top = Path(command[1]).stem
    modified = emit(work, command, "netmap")
    driver = modified["definitions"][top]["signals"][output]["drivers"]["drive"]["source"]
    primary = dict(driver, file=command[1])
    apply(work, broken, original)
    trace = [dict(sample=i, after=y, before=old if i > 1 else None)
             for i, (_, y, old) in enumerate(prefix, 1)]
    trace.append(dict(checked=count, engine="interpreter", samples=count, status="ok"))
    build = dict(version=1, top=command[1], libs=command[3::2])
    sim = build | dict(sim="short.jsonl")
    active = set(spec.GRAPH)
    verify(request(warm, sim), top, active, active, trace)
    changed = affected(spec.GRAPH, Path(path).stem)
    steps = [("check", original, build, set()), ("replay", original, sim, set()),
             ("fault", broken, sim, None), ("repair", original, sim, changed)]
    previous = original
    schedule = {}
    times = {step: dict(cold=[], warm=[]) for step, *_ in steps}
    for i in range(rounds):
        for label, snapshot, req, rebuilt in steps:
            apply(work, previous, snapshot)
            previous = snapshot
            if not i % 2:
                reference, cold_ns = clean(command[0], snapshot, req)
            start = perf_counter_ns()
            reply = request(warm, req)
            warm_ns = perf_counter_ns() - start
            if i % 2:
                reference, cold_ns = clean(command[0], snapshot, req)
            policy = verify(reply, top, active, rebuilt, trace if "sim" in req else None,
                            (event, primary) if label == "fault" else None)
            if normalized(reply) != reference:
                raise ValueError(f"round {i+1} {label}: cold and warm responses differ")
            record = dict(policy, response_sha256=checksum(reference),
                          snapshot_sha256=checksum(encode([snapshot, req])))
            if record != schedule.setdefault(label, record):
                raise ValueError(f"round {i+1} {label}: response changed")
            times[label]["cold"].append(cold_ns)
            times[label]["warm"].append(warm_ns)
    fault = dict(name=name, file=path, line=1+files[path][:files[path].index(before)].count("\n"))
    return dict(prefix=count, fault=fault, schedule=schedule, times_ns=times, rounds=rounds)


def cli_cost(work, command, mapping, rows, rounds):
    case = SimpleNamespace(vectors=rows)
    inputs = work / "vectors.jsonl"
    inputs.write_text(vectors_text(case))
    runs = {}
    for i in range(rounds):
        start = i % len(ORDER)
        for target in ORDER[start:] + ORDER[:start]:
            args = ["--sim", inputs.name, "--batch-size", "64"] if target == "sim" else ["--emit", target]
            data, stats = cold(work, [*command, *args])
            if not i:
                if target == "sim":
                    verify_trace(case, data.decode())
                elif stats["sha256"] != mapping["outputs"][target]["sha256"]:
                    raise ValueError(f"stale {target}")
                runs[target] = dict(sha256=stats["sha256"], bytes=len(data), ns=[], peak_kib=[])
            if stats["sha256"] != runs[target]["sha256"]:
                raise ValueError(f"round {i+1}: {target} digest changed")
            for key in ("ns", "peak_kib"):
                runs[target][key].append(stats[key])
    return dict(cold=runs, cold_rounds=rounds, order=ORDER, samples=len(rows),
                vectors_sha256=digest(inputs), batch_size=64)


def measure(binary, spec, rounds, cold_rounds, *, source_root=ROOT):
    identity = digest(binary)
    rows, _ = spec.suite()
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        command = project(work, binary, spec, source_root=source_root)
        files = {p.name: p.read_text() for p in work.glob("*.xdl")}
        mapping = emit(work, command, "netmap")
        counts = inventory(emit(work, command, "ir"), mapping, files, spec.GRAPH)
        with launch(work, [binary, "--session-v1"]) as warm:
            try:
                edits = paired(work, command, spec, files, rows, rounds, warm)
                finish(warm, 1)  # A deliberate E_MISMATCH occurred.
            finally:
                if warm.poll() is None:
                    warm.kill()
        runs = cli_cost(work, command, mapping, rows, cold_rounds)
    if digest(binary) != identity:
        raise ValueError("compiler changed during replay")
    cpu = next(s.split(":", 1)[1].strip() for s in Path("/proc/cpuinfo").read_text().splitlines()
               if s.startswith("model name"))
    return dict(compiler=identity, version=version(binary, "--version"), timer=version("/usr/bin/time", "--version"),
                python=platform.python_version(), cpu=cpu, kernel=platform.release(),
                top=mapping["top"], seed=spec.SEED, sources=mapping["sources"], counts=counts, **runs, **edits)


def main():
    from ..example_history import ROOT as HISTORY

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=("fir", "cordic", "fixed", "rle"))
    parser.add_argument("--compiler", required=True, type=Path)
    parser.add_argument("--rounds", type=int, default=101)
    parser.add_argument("--cold-rounds", type=int, default=11)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    binary = args.compiler.resolve(strict=True)
    if min(args.rounds, args.cold_rounds) < 1 or (args.json and args.json.resolve() == binary):
        parser.error("choose positive round counts and a separate report path")
    spec = import_module("." + args.case, __package__)
    report = measure(binary, spec, args.rounds, args.cold_rounds, source_root=HISTORY)
    print(report["top"], report["counts"], "fault", report["fault"], "prefix", report["prefix"])
    for key, pair in report["times_ns"].items():
        print(key, "cold/warm p50,p95 ns", *(percentiles(values) for values in pair.values()))
    for key, values in report["cold"].items():
        print(key, "p50,p95 ns", percentiles(values["ns"]), "max RSS KiB", max(values["peak_kib"]))
    if args.json:
        args.json.write_text(json.dumps(report, separators=(",", ":"))+"\n")


if __name__ == "__main__":
    main()
