"""Replay the same observations against the generated, fixed and native designs."""

import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ..baselines.runner import FORMATS, hardware
from ..stage6a.oracle import vectors_text, verify_trace
from ..stage7a.runner import check_hierarchy
from ..stage13.hardware import logic
from . import HERE, cases
from .controls import MANUAL, sources

EMIT = [*FORMATS, "netmap", "ir", "signature"]


def equal(actual, expected, where):
    if actual != expected:
        raise ValueError(f"{where}: {actual!r} != {expected!r}")


def files(case, variant):
    top = case.name + ".xum"
    folder = HERE / "grouped" if variant == "grouped" else HERE
    if variant in ("external", "manual"):
        text = sources(case.name, case.params, manual=variant == "manual")
        params = {}
    else:
        text = {top: (folder / top).read_text()}
        params = case.params
    if case.domains:
        leaf = (HERE / "priority" / (variant + ".xum")
                if variant in ("direct", "function") else folder / "slot.xum")
        text["slot.xum"] = leaf.read_text()
    return text, dict(version=1, top=top, params=params, libs=list(text)[1:])


def session(work, compiler, requests):
    body = "".join(json.dumps(r) + "\n" for r in requests)
    p = subprocess.run([compiler, "--session-v1"], cwd=work, input=body, text=True,
                       capture_output=True, timeout=90)
    replies = [json.loads(line) for line in p.stdout.splitlines()]
    equal(len(replies), len(requests), p.stderr[:500])
    equal(p.returncode, int(any(not r["ok"] for r in replies)), "V1 exit status")
    return replies


def paths(case, variant, artifacts):
    top = case.name
    mapping = artifacts["netmap"]
    ir = artifacts["ir"]
    defs = ir.get("definitions", {top: ir})
    graph = {top: {}}
    expected_paths = {top: top}
    state = []
    n, w = case.params["N"], case.params["W"]
    coord = variant not in ("manual", "external")
    pins = ["clk", "rst", "flush", "stop", "src_data", "src_valid", "src_ready",
            "dst_data", "dst_valid", "dst_ready"]
    if case.domains:
        leaf = f"slot$W${w}"
        graph[leaf] = {}
        registers = {"full": 1, "stored": w} if variant == "direct" else {"held": w+1}
        actual = {k: v["width"] for k, v in defs[leaf]["signals"].items() if v["role"] == "register"}
        equal(actual, registers, "slot state")
        for i in range(n):
            site = f"u$gen${i}" if coord else f"u{i}"
            graph[top][site] = leaf
            expected_paths[f"{top}.{site}"] = leaf
            for reg in registers:
                state.append(f"{top}.{site}.{reg}")
            inst = mapping["definitions"][top]["instances"][site]
            for fmt in FORMATS:
                equal(inst[fmt]["name"], site, f"{fmt} instance")
        for key, unit in defs.items():
            if key == leaf and variant == "grouped":
                equal(unit.get("interface_pins", {}), {}, "slot grouping")
                for field in ("d", "q"):
                    equal(unit["signals"][field]["layout"]["name"], "Word", field)
                continue
            info = unit["interface_pins"]
            equal(info, mapping["definitions"][key]["interface_pins"], key)
            if key == top:
                equal(artifacts["signature"]["interface_pins"], info, "signature")
            equal(set(info), set(pins[4:]), "interface pins")
            for pin, item in info.items():
                expected = "sink" if pin.startswith("src_") else "source"
                equal((item["kind"], item["role"], item["path"]),
                      ("Link", expected, pin.replace("_", ".")), pin)
                want = "input" if pin in case.inputs else "output"
                equal(unit["signals"][pin]["direction"], want, pin)
    elif coord:
        if top == "sum_tree":
            want = {f"node$gen${i}" for i in range(1, 2*n)}
        else:
            want = {f"term$gen${j}${i}" for i in range(n) for j in range(case.params["M"])}
        signals = mapping["definitions"][top]["signals"]
        equal({k for k in signals if k.startswith(("node$", "term$"))}, want, top)
    equal(mapping["paths"], expected_paths, "instance inventory")
    check_hierarchy(mapping["definitions"], graph)
    counts = dict(definitions=len(defs), slots=state,
                  ir_nodes=sum(len(d["nodes"]) for d in defs.values()),
                  bindings=sum("bind" in s for u in defs.values() for s in u["signals"].values()))
    return graph, counts, pins if case.domains else [*case.inputs, *case.outputs]


def replay(work, compiler, case, variant, quick):
    text, request = files(case, variant)
    for name, data in text.items():
        (work / name).write_text(data)
    (work / "stim.jsonl").write_text(vectors_text(case))
    request.update(emit=EMIT, sim="stim.jsonl")
    cold, hot = session(work, compiler, [request, request])
    if not cold["ok"] or not hot["ok"]:
        raise ValueError(cold.get("diagnostic") or hot["diagnostic"])
    for key in ("artifacts", "trace"):
        if cold[key] != hot[key]:
            raise ValueError(f"{case.key}/{variant}: stale {key}")
    equal((cold["plan_reused"], hot["plan_reused"], hot["rebuilt"]), (False, True, []), "reuse")
    equal(set(hot["reused"]), set(cold["rebuilt"]), "hot definitions")
    verify_trace(case, "\n".join(map(json.dumps, cold["trace"])))
    artifacts = cold["artifacts"]
    graph, metrics, order = paths(case, variant, artifacts)
    top = request["top"]
    metrics["top_lines"] = sum(bool(line.split("//")[0].strip()) for line in text[top].splitlines())
    metrics["link_bindings"] = text[top].count("src.data =") + text[top].count("src.valid =") + text[top].count("dst.ready =")
    if variant == "grouped":
        metrics["link_bindings"] = text[top].count("d = d[") + text[top].count("ready_out =")
    if not quick:
        result = metrics["hardware"] = {}
        for fmt in FORMATS:
            hardware(work, SimpleNamespace(GRAPH=graph), case, fmt, artifacts[fmt], None,
                     case.state_bits)
            raw = json.loads((work / "raw.json").read_text())["modules"][case.name]
            equal(list(raw["ports"]), order, f"{fmt} top port order")
            net = json.loads((work / "mapped.json").read_text())["modules"][case.name]
            if case.domains:
                net["ports"].update(ready_out=net["ports"]["dst_ready"],
                                    ready_in=net["ports"]["src_ready"])
            result[fmt] = logic(net)
            equal(result[fmt]["flops"], case.state_bits, f"{fmt} register bits")
    return metrics


def suite(compiler, quick):
    report = {}
    for case, counts in cases():
        variants = ["native", "external"]
        if case.params == MANUAL[case.name]:
            variants.append("manual")
        if case.domains:
            variants.extend(["direct", "function", "grouped"])
        item = report[case.key] = dict(samples=len(case.vectors), traffic=counts, designs={})
        for variant in variants:
            with TemporaryDirectory(prefix="xumi-96-") as tmp:
                item["designs"][variant] = replay(Path(tmp), compiler, case, variant, quick)
    return report
