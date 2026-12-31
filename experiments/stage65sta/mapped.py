"""Replay the physical cell JSON on both numbered and historical event streams."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json

from xumi_tools.replay.runner import replay
from ..stage57sta.reference import CORNERS, TYP, digest, require
from ..stage64map.__main__ import reject, save, view
from ..stage65flow import HERE as FLOW, export, reference
from ..stage65flow.__main__ import previous
from .paths import TOP, fence


def faults(work, design, cells, inputs, flow):
    result = {}
    for name in ("clock", "swap", "drop"):
        altered = deepcopy(design)
        module = altered["modules"][TOP]

        def pins(label):
            return module["cells"][cells[label]]["connections"]

        retry = pins(fence("tx")[1])
        if name == "clock":
            retry["CLK"] = module["ports"]["rx_clk"]["bits"]
        elif name == "swap":
            request, answer = (pins(label) for label in fence("rx")[3:6:2])
            request["D"], answer["D"] = answer["D"], request["D"]
        else:
            retry["D"] = ["0"]
        changed = dict(inputs, netlist=save(work/f"{name}.json", altered))
        if name == "swap":
            stale = reject("receipt does not match artifacts", **changed, receipt=inputs["model_root"]/"receipt.json")
        row = replay(**changed)
        require(row["status"] == row["functional_replay"] == "failed" and row["checked"] == flow["events"]
                and len(row["pins"]["mismatches"]) == int(name == "clock"), row)
        if name == "drop":
            source = flow["cases"]["lose_retry"]
            require(row["first"]["event"] == source["first"]["event"] and row["mismatches"] == source["errors"],
                    "retry failure differs from the source mutation")
        result[name] = {k: row[k] for k in ("first", "mismatches", "pins", "inputs")}
        print(name, row["first"], row["mismatches"])
    return dict(mutations=result, rejected=stale)


def exercise(out, libs, evidence, design, cells, links):
    netlist = out/"related/cells.json"
    mapping = dict(cells={**evidence["resources"]["cells"], "$scopeinfo": 3}, links=links, files=evidence["files"])
    flow = json.loads((FLOW/"results.json").read_bytes())
    events, stats = reference()
    require(stats["counts"]["both"] > 0 and stats["tx"]["reissued"] > 0 and stats["rx"]["reissued"] > 0,
            "missing simultaneous or repeated restart cases")
    records = {}
    for name, samples, key in (("restart", events, "vectors_sha256"), ("legacy", previous(), "legacy_sha256")):
        work = out/name
        work.mkdir()
        export(work, samples)
        template = json.loads((work/"contract.json").read_bytes())
        vectors = work/"vectors.jsonl"
        require(template["top"] == TOP and not template["warmup"] and not template["links"]
                and digest(vectors) == flow[key], name)

        def simulate(corner):
            return view(work/corner, corner, libs, template, mapping, netlist, vectors, None)

        with ThreadPoolExecutor(3) as pool:
            reports = dict(zip(CORNERS, pool.map(simulate, CORNERS), strict=True))
        inputs, report = reports[TYP]
        require(all(r == report for _, r in reports.values()) and report["pins"]["checked"] == 36
                and report["tools"]["yosys"] == evidence["tools"]["yosys"]["sha256"],
                "different digital models or pin coverage")
        records[name] = {k: report[k] for k in ("checked", "clocks", "inputs", "model", "pins", "status",
                                                "binding", "timing", "tools", "outputs", "warmup")}
        if name == "restart":
            require(digest(work/"contract.json") == flow["contract_sha256"], "template drift")
            failures = faults(work, design, cells, inputs, flow)
    return dict(corners=list(CORNERS), links=links, streams=records, **failures)
