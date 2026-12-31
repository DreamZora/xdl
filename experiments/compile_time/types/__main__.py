"""Evaluate the bounded type argument before invoking the real Xumi compiler."""
import argparse
from collections import Counter
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.stage78lang.replay import call, require
from experiments.stage92.mask.clients import pack, testbench
from experiments.stage92.mask.replay import FORMATS, gate_cost, simulate
from experiments.stage96.runner import session
from . import HERE, PLAIN, flow, sorter_files, sorting
from .specialize import SOURCE, render, specialize
from .edits import check_edits, propagation

LAYOUTS = {
    "Pair": dict(name="Pair", width=8, fields=[
        dict(name="upper", low=3, width=5, type="uint[5]"),
        dict(name="lower", low=0, width=3, type="uint[3]")]),
    "Flags": dict(name="Flags", width=2, fields=[
        dict(name="ok", low=1, width=1, type="bit"),
        dict(name="fresh", low=0, width=1, type="bit")]),
    "Mark": dict(name="Mark", width=2, variants=["Start", "Data", "End"]),
}


def mixed():
    rows = []
    for t, a, b, x, y in product(range(2), *[range(4)]*4):
        pins = dict(take_b=t, a=a, b=b, x=x, y=y)
        expected = dict(framed=[2*a, 2*b+1][t], reverse=[2*b+1, 2*a][t],
                        control=[2*x+1, 2*y][t])
        rows.append(dict(inputs=pins, expect=expected))
    return dict(take_b=1, a=2, b=2, x=2, y=2), dict(framed=3, reverse=3, control=3), rows


def prepare(work, name, variant):
    files = {}
    if name == "mixed":
        top = "mixed"
        files["mixed.xum"] = (HERE / "mixed.xum").read_text()
        kinds, extra, params = ["Mark", "Flags"], 1, {}
        inputs, outputs, rows = mixed()
    elif name == "sort":
        top = "Sort8"
        files = {p.name: p.read_text() for p in sorter_files(variant == "inline")}
        kinds, extra, params = ["Pair"], 4, {}
        inputs, outputs, rows = sorting()
    else:
        top = "stream"
        file = "inline.xum" if variant == "inline" else "stream.xum"
        files["stream.xum"] = (HERE / "flow" / file).read_text()
        kinds, extra = ["Mark"], int(name.removeprefix("stream"))
        params = dict(K=extra)
        inputs, outputs, rows = flow.inputs(extra), flow.outputs(extra), flow.vectors(extra)
    if variant == "inline":
        kinds = []
    for kind in kinds:
        leaf = f"frame_{kind.lower()}.xum"
        if variant == "generic":
            files[leaf] = render(kind)
        elif variant == "derived":
            files[leaf] = (HERE / "derived" / leaf).read_text()
        else:
            text = (PLAIN / leaf).read_text()
            if variant == "query":
                width = LAYOUTS[kind]["width"]
                text = text.replace(f"uint[{width} + K]", f"uint[$packed_width({kind}) + K]")
            files[leaf] = text
    for filename, text in files.items():
        (work / filename).write_text(text)
    (work / "sim.jsonl").write_text("".join(json.dumps(row)+"\n" for row in rows))
    top_file, *libs = files
    request = dict(version=1, top=top_file, libs=libs, params=params, sim="sim.jsonl",
                   emit=["ir", "signature", "netmap"])
    command = [top_file, *[t for p in libs for t in ("--lib", p)],
               *[t for p, value in params.items() for t in ("-P", f"{p}={value}")]]
    return top, request, command, inputs, outputs, rows, kinds, extra


def check_graph(artifacts, top, kinds, extra):
    ir = artifacts["ir"]
    defs = ir.get("definitions", {top: ir})
    paths = artifacts["netmap"]["paths"]
    counts = Counter(paths.values())
    for kind in kinds:
        symbol = f"frame_{kind.lower()}$K${extra}"
        signals = defs[symbol]["signals"]
        for name in ("a", "b", "chosen", "item"):
            require(signals[name]["layout"] == LAYOUTS[kind], (kind, name, signals[name]))
        require(signals["frame"]["width"] == LAYOUTS[kind]["width"] + extra, kind)
        expected = 48 if top == "Sort8" else 2 if kind == "Mark" and top == "mixed" else 1
        require(counts[symbol] == expected, counts)
    return dict(definitions=len(defs), instances=len(paths)-1,
                nodes=sum(len(d["nodes"]) for d in defs.values()))


def run(work, exe, name, variant, old):
    top, req, args, inputs, outputs, rows, kinds, extra = prepare(work, name, variant)
    cold, hot = session(work, exe, [req, req])
    require(cold["ok"] and hot["ok"], (cold.get("diagnostic"), hot.get("diagnostic")))
    require(cold["artifacts"] == hot["artifacts"] and not hot["rebuilt"] and hot["plan_reused"],
            "hot project differs")
    expected = [dict(sample=i, before=r.get("before"), after=r["expect"])
                for i, r in enumerate(rows, 1)]
    expected.append(dict(checked=len(rows), engine="interpreter", samples=len(rows), status="ok"))
    require(cold["trace"] == hot["trace"] == expected, (name, variant))
    graph = check_graph(cold["artifacts"], top, kinds, extra)
    (work / "rows.txt").write_text("".join("".join(pack(r["inputs"], inputs))+"\n" for r in rows))
    (work / "bench.v").write_text(testbench(inputs, outputs, top, rows))
    observations = [pack(r[phase], outputs) for r in rows for phase in ("before", "expect") if phase in r]
    if variant in ("inline", "plain"):
        prev, = session(work, old, [req])
        require(prev["ok"] and prev["trace"] == expected and
                prev["artifacts"]["signature"] == cold["artifacts"]["signature"], (name, variant))
    costs, exports = {}, {}
    for fmt in FORMATS:
        cmd = [exe, *args, "--no-source-comments"]
        costs[fmt], sources = gate_cost(work, cmd, top, fmt, inputs, outputs)
        ports = json.loads((work / "generic.json").read_bytes())["modules"][top]["ports"]
        require(list(ports) == [*inputs, *outputs], (name, variant, fmt, "port order"))
        exports[fmt] = (work / ("dut."+fmt)).read_bytes()
        if variant in ("inline", "plain"):
            prior = call(work, old, *args, "--emit", fmt, "--no-source-comments")
            require(exports[fmt] == prior.encode(), (name, variant, fmt, "baseline compiler"))
        for file in sources:
            for i, (want, got) in enumerate(zip(observations, simulate(work, file, top), strict=True), 1):
                require(want == got.split(), (name, variant, fmt, file, i, want, got))
    return (dict(samples=len(rows), observations=len(observations), graph=graph, costs=costs),
            cold["artifacts"]["signature"], exports)


def resize(work, exe):
    # Grow only the upper field. All 512 codes reach each selected input.
    rows = []
    for i, side in product(range(512), range(2)):
        options = [(i, i % 16), (511 - i, 15 - (i % 16))]
        code, trailer = options[side]
        pins = dict(take_b=side, a=i, b=511 - i, ta=options[0][1], tb=options[1][1])
        rows.append(dict(inputs=pins, expect=dict(chosen=code, frame=16*code + trailer)))

    reference = None
    for variant in ("plain", "query", "derived", "generic"):
        prepare(work, "sort", variant)
        leaf = work / "frame_pair.xum"
        text = (SOURCE if variant == "generic" else leaf).read_text()
        wider = text.replace("upper: uint[5]", "upper: uint[6]")
        leaf.write_text(specialize(wider, "Pair") if variant == "generic" else wider)
        if variant == "plain":
            error = call(work, exe, leaf.name, "--emit", "signature", fails=True)
            require("E_TYPE: expected Uint(12), got Uint(13)" in error, error)
            continue
        (work / "resize.jsonl").write_text("".join(json.dumps(row)+"\n" for row in rows))
        cmd = [exe, leaf.name]
        trace = call(work, *cmd, "--sim", "resize.jsonl").splitlines()
        require(json.loads(trace[-1])["checked"] == len(rows), variant)
        sig = json.loads(call(work, *cmd, "--emit", "signature"))
        require(sig["outputs"]["chosen"]["layout"]["fields"][0]["width"] == 6 and
                sig["outputs"]["frame"]["width"] == 13, sig)
        body = {fmt: call(work, *cmd, "--emit", fmt, "--no-source-comments") for fmt in FORMATS}
        if reference is None:
            reference = body
        require(body == reference, (variant, "resized output differs"))
    return dict(plain=error, samples=len(rows), width=13)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("baseline", type=Path)
    p.add_argument("compiler", type=Path)
    args = p.parse_args()
    old, exe = (x.resolve(strict=True) for x in (args.baseline, args.compiler))
    report = {}
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        raw = call(work, exe, SOURCE, "--emit", "signature", fails=True)
        require("E_SYNTAX" in raw, raw)
        report["not_native"] = raw.replace(str(SOURCE), SOURCE.name)
        (work / "frame_pair.xum").write_text(render())
        legacy = call(work, old, "frame_pair.xum", "--emit", "signature", fails=True)
        require("E_CALL" in legacy and "$packed_width" in legacy, legacy)
        report["old_query"] = legacy
        invalid = call(work, exe, HERE / "derived/frame_pair.xum", "-P", "SIZE=9",
                       "--emit", "signature", fails=True)
        require("E_PARAM" in invalid and "SIZE" in invalid, invalid)
        report["override"] = invalid.replace(str(HERE), ".")
        for name in ("sort", "stream4", "stream17", "mixed"):
            result = report[name] = {}
            variants = ["generic"] if name == "mixed" else [
                "inline", "plain", "query", "derived", "generic"]
            for variant in variants:
                out, sig, exports = run(work, exe, name, variant, old)
                if variant == "inline":
                    expected = sig
                if variant == "plain":
                    plain = exports
                    require(expected == sig, (name, variant, "external signature changed"))
                if name != "mixed" and variant in ("query", "derived", "generic"):
                    require(sig == expected and exports == plain, (name, variant, "different outputs"))
                result[variant] = out
            if name != "mixed":
                require(all(r["costs"] == result["inline"]["costs"] for r in result.values()), name)
            _, req, *_ = prepare(work, name, "generic")
            result["faults"] = check_edits(work, exe, name, req)
            if name == "mixed":
                result["unrelated"] = propagation(work, exe, req)
        report["resize"] = resize(work, exe)
        print(json.dumps(report, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
