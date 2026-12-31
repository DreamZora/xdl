"""Compare scalar formulas and constant lists across an edit, fault and undo."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage6a.oracle import vectors_text, verify_trace
from ..stage7a.runner import check_hierarchy, check_ports
from ..stage13.hardware import logic
from ..stage78lang import require
from ..stage96.runner import EMIT, session
from ..stage97.components import FORMATS
from ..syntax.check import simulate
from ..syntax.verify_rtl import check_language, run
from .cases import buttons, octets, pixels

HERE = Path(__file__).resolve().parent


def projects():
    yield dict(
        leaf="expand8", site="convert", param="W",
        original=(pixels(False), [5, 6, 5]), edited=(pixels(True), [5, 5, 5, 1]),
        explicit=[("const N = 3", "const N = 4"),
                  ("i == 2 ? 11 : 16", "i == 2 ? 10 : i == 3 ? 15 : 16")],
        wrong=("i == 1 ? 5", "i == 1 ? 6"), swapped=[6, 5, 5], first=(2, "octets", 8, 4))
    limits, changed = [3, 8, 2, 8], [3, 5, 2, 8, 5]
    yield dict(
        leaf="debounce", site="key", param="K",
        original=(buttons(limits), limits), edited=(buttons(changed), changed),
        explicit=[("const N = 4", "const N = 5"),
                  ("i == 2 ? 2 : 8", "i == 2 ? 2 : i == 3 ? 8 : 5")],
        wrong=("i == 0 ? 3 : i == 2 ? 2 : 8", "i == 1 ? 3 : i == 2 ? 2 : 8"),
        swapped=[8, 3, 2, 8], first=(4, "filtered", 5, 6))


def replace(text, edits):
    for old, new in edits:
        require(text.count(old) == 1, old)
        text = text.replace(old, new)
    return text


def check_wiring(module, alpha):
    source = module["ports"]["pixel"]["bits"]
    destination = module["ports"]["octets"]["bits"]
    require(set(destination) == set(source), destination)
    for bit, net in enumerate(source):
        mask = sum(1 << j for j, wire in enumerate(destination) if wire == net)
        require(mask == octets(1 << bit, alpha), (bit, mask, alpha))


def hardware(work, case, graph, fmt, text):
    top = case.name
    filename = "dut." + fmt
    (work / filename).write_text(text)
    run(work, "yosys", "-q", "-p",
        f"{FORMATS[fmt]} {filename}; hierarchy -check -top {top}; proc; check -assert; "
        "write_json raw.json; write_verilog -noattr raw.v; "
        "synth -flatten -noabc; check -assert; scc -expect 0; "
        "write_json mapped.json; write_verilog -noattr mapped.v")
    raw = json.loads((work / "raw.json").read_text())["modules"]
    check_hierarchy(raw, graph, netlist=True)
    check_ports(raw[top], case.inputs, case.outputs)
    for cell in raw[top]["cells"].values():
        require("mux" not in cell["type"].lower(), (top, fmt, cell))
    mapped = json.loads((work / "mapped.json").read_text())["modules"][top]
    check_ports(mapped, case.inputs, case.outputs)
    cost = logic(mapped)
    require(cost["flops"] == case.state_bits, (top, fmt, cost))
    cost["muxes"] = sum("MUX" in c["type"] for c in mapped["cells"].values())
    if top == "unpack_pixel":
        require(cost["combinational"] == 0, cost)
        check_wiring(mapped, case.outputs["octets"] == 32)
    for source in (filename if fmt in ("v", "sv") else "raw.v", "mapped.v"):
        dialect = source.split(".")[-1]
        if source != filename:
            (work / "dut.v").write_bytes((work / source).read_bytes())
        check_language(work, dialect)
        simulate(work, case, case.vectors, dialect)
    return cost


def validate(work, spec, case, values, result):
    require(result["ok"], result.get("diagnostic"))
    verify_trace(case, "\n".join(map(json.dumps, result["trace"])))
    artifacts = result["artifacts"]
    top = case.name
    children = {f"{spec['site']}$gen${i}": f"{spec['leaf']}${spec['param']}${k}"
                for i, k in enumerate(values)}
    graph = {top: children, **{key: {} for key in children.values()}}
    check_hierarchy(artifacts["netmap"]["definitions"], graph)
    defs = artifacts["ir"]["definitions"]
    for node in defs[top]["nodes"]:
        require(node["op"] in ("ref", "slice", "bit_at", "cat"), node)
    state = sum(signal["width"] for key in children.values()
                for signal in defs[key]["signals"].values() if signal["role"] == "register")
    require(state == case.state_bits, (top, state))
    costs = {fmt: hardware(work, case, graph, fmt, artifacts[fmt]) for fmt in FORMATS}
    return dict(config=values, samples=len(case.vectors), instances=list(children.values()),
                ir_nodes=sum(len(d["nodes"]) for d in defs.values()), costs=costs)


def first_difference(base, bad, expected):
    require(not bad["ok"] and bad["diagnostic"]["code"] == "E_MISMATCH", bad.get("diagnostic"))
    event = bad["diagnostic"]["event"]
    require(event["phase"] == "after" and
            (event["index"], event["signal"], event["expected"], event["actual"]) == expected,
            event)
    require(bad["trace"] == base["trace"][:event["index"] - 1], event)
    return event


def index_error(reply, instance, token):
    require(not reply["ok"], instance)
    diag = reply["diagnostic"]
    require(diag["code"] == "E_CONST" and diag["instance"] == instance and
            token in diag["message"] and not reply.get("trace"), diag)
    return {field: diag[field] for field in ("code", "instance", "primary")}


def project(work, exe, spec, explicit):
    original, values = spec["original"]
    edited, new_values = spec["edited"]
    top, leaf = work / (original.name + ".xum"), work / (spec["leaf"] + ".xum")
    text = ((HERE / "explicit" if explicit else HERE) / top.name).read_text()
    top.write_text(text)
    leaf.write_text((HERE / leaf.name).read_text())
    if explicit:
        changes, fault = spec["explicit"], spec["wrong"]
    else:
        changes = [(str(values), str(new_values))]
        fault = str(values), str(spec["swapped"])
    (work / "original.jsonl").write_text(vectors_text(original))
    (work / "edited.jsonl").write_text(vectors_text(edited))
    req = dict(version=1, top=top.name, libs=[leaf.name], emit=EMIT, sim="original.jsonl")
    change = dict(req, sim="edited.jsonl", overlays={str(top): replace(text, changes)})
    wrong = dict(req, overlays={str(top): replace(text, [fault])})
    faults = []
    if original.name == "keys":
        lookup = "samples(i)" if explicit else "$at(SAMPLES, i)"
        for index in ("i + 1", "raw"):
            source = replace(text, [(lookup, lookup.replace("i)", index + ")"))])
            faults.append(dict(req, overlays={str(top): source}))
    base, repeat, hot, bad, *errors, undo = session(work, exe, [req, req, change, wrong, *faults, req])
    clean, = session(work, exe, [change])
    require(repeat["ok"] and repeat["plan_reused"] and not repeat["rebuilt"], top.name)
    for item, reference in ((repeat, base), (hot, clean), (undo, base)):
        require(item["ok"] and reference["ok"], item.get("diagnostic"))
        require(all(item[k] == reference[k] for k in ("artifacts", "trace")), top.name)
    require(not hot["plan_reused"] and not undo["plan_reused"], top.name)
    index = {}
    if errors:
        shifted, dynamic = errors
        index["shifted"] = (first_difference(base, shifted, (3, "filtered", 4, 2)) if explicit
                            else index_error(shifted, "keys.key$gen$3", "index 4"))
        index["dynamic"] = index_error(dynamic, "keys.key$gen$0", "raw")
    comparison = dict(original=validate(work, spec, original, values, base),
                      edited=validate(work, spec, edited, new_values, hot),
                      rebuilt=hot["rebuilt"], reused=hot["reused"],
                      swapped=first_difference(base, bad, spec["first"]))
    return comparison, index


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, help="compile explicit sources with this binary")
    args = parser.parse_args()
    results = {}
    for spec in projects():
        name = spec["original"][0].name
        with TemporaryDirectory() as temp:
            work = Path(temp)
            old, before = project(work, (args.baseline or args.compiler).resolve(), spec, True)
            new, after = project(work, args.compiler.resolve(), spec, False)
            require(old == new, (name, old, new))
            if before:
                new["lookup_errors"] = dict(explicit=before, lists=after)
            results[name] = new
    print(json.dumps(results, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
