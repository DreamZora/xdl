"""Replay explicit and generated XDL, keeping independent endpoint and clock checks."""
import argparse
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from xdl_tools.wiring.check import verify
from ..axi_lite.replay import simulation
from ..baselines.runner import check_fault, hardware, project
from ..stage5.runner import edit
from ..stage6a.oracle import vectors_text
from ..stage7a.runner import check_hierarchy, invoke, success
from ..stage7d.measure import digest, version
from .cases import FIRST, case, intent, noc, tx
from .emit import HERE, LINKS, template
from .groups import End, expand, render, verify_shape

FORMATS = ("sv", "v", "rtlil", "gates")


def emit(work, command, fmt):
    args = ["--emit", fmt]
    if fmt in FORMATS:
        args.append("--no-source-comments")
    text = success(invoke(work, command, *args))
    return text if fmt in FORMATS else json.loads(text)


def ignore_spans(obj):
    if isinstance(obj, dict):
        return {k: ignore_spans(v) for k, v in obj.items() if k != "at"}
    if isinstance(obj, list):
        return [ignore_spans(v) for v in obj]
    return obj


def signature(work, command, spec, bits, wires):
    ir = emit(work, command, "ir")
    mapping = emit(work, command, "map")
    check_hierarchy(ir["definitions"], spec.GRAPH)
    expected = {p.name: digest(work / p.name) for p in spec.SOURCES}
    if mapping["sources"] != expected:
        raise ValueError("stale sources")
    actual = sum(s["width"] for key in mapping["paths"].values()
                 for s in ir["definitions"][key]["signals"].values() if s["role"] == "register")
    if actual != bits:
        raise ValueError(f"expected {bits} register bits, got {actual}")
    origins = verify_shape(wires, ir, mapping) if wires else None
    verify(intent(ir["top"]), {}, ir, mapping)
    return ignore_spans(ir), origins


def cross(top):
    links = list(LINKS[top])
    first = links[0]
    if top == "AxiLoop":
        names = first.left.resolve(first.shape)
        names.update(awaddr="wdata", wdata="awaddr")
        links[0] = replace(first, left=End("bridge", names))
    elif top == "RoundRobinTx":
        # Cross both directions, leaving the arbitration logic intact.
        a, b = links[:2]
        links[:2] = replace(a, left=b.left), replace(b, left=a.left)
    elif top == "Mac2":
        links[0] = replace(first, left=End("first", dict(activation="weight", partial="sum_out")))
    elif top == "Fabric":
        links[0] = replace(first, right=End("core", first.right.pins | dict(ready="take_right")))
    else:
        raise ValueError(top)
    return expand(links)


def reject(fn, marker):
    try:
        fn()
    except ValueError as error:
        if marker in str(error):
            return str(error)
        raise
    raise ValueError(f"missed {marker}")


def inject(work, command, fixture, wires):
    top = fixture.name
    path = work / command[1]
    original = path.read_text()
    crossed = cross(top)
    marker, fault = FIRST[top]
    path.write_text(render(template(top), crossed))
    ir, mapping = emit(work, command, "ir"), emit(work, command, "map")
    verify_shape(crossed, ir, mapping)
    error = reject(lambda: verify(intent(top), {}, ir, mapping), marker)
    check_fault(invoke(work, command, "--sim", "vectors.jsonl"), command, fixture, fault)
    path.write_text(original)
    report = dict(shape="accepted", independent=error, first=fault)
    if top == "Fabric":
        path.write_text(render(template(top, order="msb"), wires))
        ir, mapping = emit(work, command, "ir"), emit(work, command, "map")
        verify_shape(wires, ir, mapping)
        report["wrong_order"] = reject(lambda: verify(intent(top), {}, ir, mapping), "pair.left_valid")
        path.write_text(original)
    if top == "RoundRobinTx":
        grant = work / "Grant.xdl"
        source = grant.read_text()
        old, new, cycle, pin, got = tx.FAULTS["ignored_backpressure"]
        grant.write_text(edit(source, old, new))
        ir, mapping = emit(work, command, "ir"), emit(work, command, "map")
        verify_shape(wires, ir, mapping)
        verify(intent(top), {}, ir, mapping)
        internal = (cycle, "after", pin, fixture.vectors[cycle-1][1][pin], got)
        check_fault(invoke(work, command, "--sim", "vectors.jsonl"), command, fixture, internal)
        report["uncovered_internal"] = internal
        grant.write_text(source)
    return report


def evaluate(work, compiler, top, synth, logical):
    spec, fixture, bits = case(top)
    command = project(work, compiler, spec)
    path = work / command[1]
    original = path.read_text()
    rows = fixture.vectors
    (work / "vectors.jsonl").write_text(vectors_text(fixture))
    baseline, _ = signature(work, command, spec, bits, None)
    explicit = simulation(work, command, "interpreter", rows)
    outputs = {fmt: emit(work, command, fmt) for fmt in FORMATS}
    wires = expand(LINKS[top])
    path.write_text(render(template(top), wires))
    graph, origins = signature(work, command, spec, bits, wires)
    actual = simulation(work, command, "interpreter", rows)
    if baseline != graph or actual != explicit:
        raise ValueError(f"{top}: changed IR or simulation")
    if len(wires) != len({w.target for w in wires}):
        raise ValueError("duplicated field")
    report = dict(samples=len(rows), bits=bits, groups=len(LINKS[top]), connections=len(wires),
                  forms=dict(explicit=len(original.encode()), expanded=path.stat().st_size,
                             template=(HERE / "templates" / (top + ".xdl.in")).stat().st_size),
                  origin=next(iter(origins.values())), inputs={p.name: digest(p) for p in spec.SOURCES},
                  vectors=digest(work / "vectors.jsonl"), candidate=digest(path),
                  faults=inject(work, command, fixture, wires))
    if top == "Fabric":
        report["audit"] = noc.audit([dict(inputs=i, after=a, before=b) for i, a, b in actual])
    if top == "RoundRobinTx":
        stats = tx.score((i, before, after) for i, after, before in actual)
        for key in ("completed", "dropped", "accepted"):
            stats[key] = list(map(len, stats[key]))
        report["audit"] = stats
    if signature(work, command, spec, bits, wires) != (graph, origins):
        raise ValueError("failed to restore sources")
    report["outputs"] = {}
    for fmt, old in outputs.items():
        text = emit(work, command, fmt)
        if text != old:
            raise ValueError(f"{top} {fmt} changed")
        report["outputs"][fmt] = (hardware(work, spec, fixture, fmt, text, None, bits)
                                  if synth else dict(sha256=sha256(text.encode()).hexdigest()))
    if top == "Mac2" and logical:
        from .library import imported
        report["library"] = imported(work, compiler, fixture, wires, actual)
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xdl"))
    cli.add_argument("--hardware", action="store_true", help="also replay before and after Yosys synthesis")
    cli.add_argument("--logical", action="store_true", help="include 20b logical import and 20c manifest")
    args = cli.parse_args()
    compiler = args.compiler.resolve(strict=True)
    report = dict(compiler=digest(compiler), hardware=args.hardware, logical=args.logical,
                  emitter_bytes=(HERE / "emit.py").stat().st_size, projects={})
    if args.hardware:
        report["tools"] = {tool: version(tool, "-V") for tool in ("yosys", "iverilog", "vvp")}
    for top in LINKS:
        with TemporaryDirectory() as tmp:
            report["projects"][top] = evaluate(Path(tmp), compiler, top, args.hardware, args.logical)
    if report["compiler"] != digest(compiler):
        raise ValueError("compiler changed during replay")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
