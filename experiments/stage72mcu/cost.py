"""Measure one real MCU with unchanged ROM and RAM and a hot cache policy edit."""
from hashlib import sha256
import json
from time import perf_counter_ns

from xumi_tools.coverage import require
from ..conv.edits.session import memory_kib, session
from ..interconnect.measure import cold, inventory
from ..r6c.edits.session import samples
from ..r7 import generate, system
from ..stage7d.check_session import request
from ..stage7d.long_session import encode
from ..stage7d.measure import digest
from ..stage8b.system import IMAGES
from . import historical


def shape(work, compiler, case):
    cmd = [compiler, *case.args]
    (work/"clock.xdlt").write_text("timing for DmaSoc { clock clk = 10ns }\n")
    results, costs = {}, {}
    for output in ("ir", "map", "timing", "sv"):
        extra = ["--timing", "clock.xdlt"] if output == "timing" else []
        body, costs[output] = cold(work, [*cmd, *extra, "--emit", output])
        if output != "sv":
            results[output] = json.loads(body)
    ir, mapping = results["ir"], results["map"]
    comb = {name for name, unit in ir["definitions"].items() if not unit["domains"]}
    result = inventory(ir, mapping, results["timing"], "DmaSoc", case.graph, 18, comb)
    require(mapping["outputs"]["sv"]["sha256"] == costs["sv"]["sha256"]
            and mapping["sources"] == {p.name: digest(p) for p in work.glob("*.xdl")}
            and mapping["images"] == {k: digest(work/path) for k, path in IMAGES.items()},
            "wrong hardware or image mapping")
    images = {}
    for path, symbol in mapping["paths"].items():
        for mem in ir["definitions"][symbol].get("memories", {}).values():
            name = mem["image"]
            require(name not in images and mem["depth"] == 256 and mem["width"] == 32, "wrong memory")
            images[name] = mem["initial_sha256"]
            result["memory_bits"] += mem["width"]*mem["depth"]
    require(images == dict(CODE=sha256(generate.image("retry")).hexdigest(),
                           DATA=sha256(generate.data()).hexdigest()), "wrong initial data")
    return result, costs


def measure(out, compiler):
    work = out/"handoff"
    work.mkdir()
    case = system.prepare(work, "handoff", "retry")
    counts, cold_cost = shape(work, compiler, case)
    raw = historical("r7hw")["inputs"]
    require(digest(work/"vectors.jsonl") == raw["vectors"] and digest(work/"project.json") == raw["project"],
            "unexpected generated design")
    n = len(case.rows)
    data, run = cold(work, [compiler, *case.args, "--sim", "vectors.jsonl", "--batch-size", "64"])
    (work/"simulation.jsonl").write_bytes(data)
    rows = data.splitlines()
    want = samples(case.rows)
    want.append(dict(engine="interpreter", samples=n, checked=n, status="ok"))
    for i, (line, expected) in enumerate(zip(rows, want, strict=True), 1):
        require(encode(json.loads(line)) == encode(expected), f"unexpected trace sample {i}")
    run.update(samples=n, samples_per_second=round(n*10**9/run["ns"], 3))
    variants = {}
    for mode in ("handoff", "buffers"):
        source = generate.source(mode)
        (work/"DmaSoc.xdl").write_text(source)
        raw, cost = cold(work, [compiler, *case.args, "--emit", "sv"])
        variants[mode] = (source, raw.decode(), cost)
    require(variants["handoff"][1] != variants["buffers"][1], "unobserved edit")
    (work/"DmaSoc.xdl").write_text(variants["handoff"][0])
    command = dict(version=1, top="DmaSoc.xdl", images=IMAGES, emit=["sv"],
                   libs=sorted(p.name for p in work.glob("*.xdl") if p.name != "DmaSoc.xdl"))
    edits = []
    with session(work, compiler) as proc:
        for mode in ("handoff", "buffers", "handoff"):
            source, reference, cost = variants[mode]
            start = perf_counter_ns()
            (work/"DmaSoc.xdl").write_text(source)
            reply = request(proc, command)
            elapsed = perf_counter_ns()-start
            expected = {"DmaSoc"} if edits else set(case.graph)
            require(reply["ok"] is True and reply["artifacts"] == dict(sv=reference)
                    and set(reply["rebuilt"]) == expected
                    and set(reply["reused"]) == set(case.graph)-expected, f"wrong {mode} after edit")
            edits.append(dict(mode=mode, ns=elapsed, sv=cost["sha256"], rebuilt=sorted(expected),
                              reused=len(case.graph)-len(expected), **memory_kib(proc)))
    return dict(counts=counts, cold=cold_cost, simulation=run, edits=edits,
                buffers_cold=variants["buffers"][2])
