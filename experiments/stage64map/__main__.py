"""Compare the dual task's actual JSON netlist with independent buffered events."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import shutil

from extensions.ihp.sg13g2.engine.timing.sg13g2 import LIBRARIES, LIBRARY_PREFIX, TYPICAL
from xumi_tools.coverage import decode, require
from xumi_tools.replay.runner import replay, run
from ..stage7d.measure import digest
from . import DFF, HERE, TOP, delivery
from .reset import probes


def save(path, data):
    path.write_text(json.dumps(data, indent=2)+"\n")
    return path


def view(work, corner, libs, template, mapping, netlist, vectors, previous):
    work.mkdir()
    shutil.copyfile(libs/f"{LIBRARY_PREFIX}{corner}.lib", work/"view.lib")
    require(digest(work/"view.lib") == LIBRARIES[corner], "wrong Liberty")
    run(work, "yosys", "-qp", "read_liberty -ignore_miss_func view.lib; write_verilog -noattr model.v")
    model = dict(sources=["model.v"], files={"model.v": digest(work/"model.v")}, defines=[])
    plan = dict(template, model=model, cells=mapping["cells"], links=mapping["links"])
    path = save(work/"contract.json", plan)
    hashes = dict(contract=digest(path), netlist=mapping["files"]["cells.json"], vectors=digest(vectors))
    if previous is not None:
        require(hashes == previous["inputs"], f"{corner}: changed artifacts")
        hashes = previous["inputs"]
    receipt = save(work/"receipt.json", hashes)
    inputs = dict(contract_path=path, netlist=netlist, vectors=vectors, model_root=work)
    report = replay(**inputs, receipt=receipt)
    require(report["status"] == "passed" and report["binding"] == "checked"
            and report["checked"] == plan["events"] and report["timing"] == "not_run", report)
    save(work/"replay.json", report)
    print(corner, report["checked"], report["clocks"], report["pins"])
    return inputs, report


def reject(message, **inputs):
    try:
        replay(**inputs)
    except ValueError as exc:
        require(message in str(exc), str(exc))
        return message
    raise AssertionError(f"expected rejection: {message}")


def faults(work, design, mapping, inputs):
    # Keep the actual mapped inventory. Substitute only pins of the existing cells.
    lsb = mapping["aliases"][TOP+".queue.count[0]"]
    failures = {}
    for name, bad_links in (("bit_order", 2), ("clock", 1), ("clear", 0)):
        net = deepcopy(design)
        module = net["modules"][TOP]
        ports = module["ports"]
        cells = module["cells"]
        pins = cells[lsb]["connections"]
        if name == "bit_order":
            ports["queued"]["bits"].reverse()
            module["netnames"]["queued"]["bits"].reverse()
        elif name == "clock":
            pins["CLK"] = ports["rx_clk"]["bits"]
        else:
            gate, = (c for c in cells.values() if c["connections"].get("Y") == pins["D"])
            logic = gate["connections"]
            require(gate["type"] == "sg13g2_nor2_1" and logic["A"] == ports["tx_rst"]["bits"],
                    "expected synchronous clear on the queue LSB")
            logic["A"] = ports["rx_rst"]["bits"]
        changed = dict(inputs, netlist=save(work/f"{name}.json", net))
        if name == "clear":
            stale = reject("receipt does not match artifacts", **changed,
                           receipt=inputs["model_root"]/"receipt.json")
        result = replay(**changed)
        require(result["status"] == result["functional_replay"] == "failed"
                and len(result["pins"]["mismatches"]) == bad_links, result)
        failures[name] = {key: result[key] for key in ("inputs", "first", "mismatches", "pins")}
        print(name, result["first"], result["mismatches"])
    # Hide an instantiated model. Rebinding its new digest must not mask lost coverage.
    source = (inputs["model_root"]/"model.v").read_text()
    marker = f"module {DFF}("
    require(source.count(marker) == 1, "missing register model")
    missing = work/"model.v"
    missing.write_text(source.replace(marker, "module unused_register("))
    bad_digest = reject("model mismatch: model.v", **dict(inputs, model_root=work))
    plan = decode(inputs["contract_path"].read_bytes())
    plan["model"]["files"]["model.v"] = digest(missing)
    incomplete = dict(inputs, model_root=work, contract_path=save(work/"missing.json", plan))
    error = reject(f"Module `\\{DFF}' referenced in module `\\{TOP}'", **incomplete)
    return failures, dict(receipt=stale, model=bad_digest, missing=error)


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for key in ("design", "flow", "liberty", "out"):
        cli.add_argument("--"+key, type=Path, required=True)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    previous = decode((HERE/"results.json").read_bytes()) if args.compare else None
    design, mapping = delivery(args.design)
    template = decode((args.flow/"contract.json").read_bytes())
    require(template["top"] == TOP and template["warmup"] == 0 and template["links"] == []
            and template["clocks"] == {"tx_clk": "rising", "rx_clk": "rising"}, "unexpected flow contract")
    args.out.mkdir(parents=True)
    views, resets = {}, {}
    for corner in LIBRARIES:
        inputs, report = view(args.out/corner, corner, args.liberty, template, mapping,
                              args.design/"cells.json", args.flow/"vectors.jsonl",
                              previous["views"][corner] if previous else None)
        views[corner] = {k: report[k] for k in
                         ("inputs", "model", "checked", "clocks", "pins", "status", "binding", "timing")}
        observed = probes(args.out/corner/"resets", inputs)
        require(not resets or observed == resets, "different reset results across digital views")
        resets = observed
        if corner == TYPICAL:
            failures, rejected = faults(args.out, design, mapping, inputs)
    results = dict(mapping=mapping, template=digest(args.flow/"contract.json"), libraries=LIBRARIES,
                   views=views, faults=failures, rejected=rejected, tools=report["tools"])
    save(args.out/"results.json", results)
    save(args.out/"reset.json", resets)
    if args.compare:
        require(results == previous, "changed mapped replay")
        require(resets == decode((HERE/"reset.json").read_bytes()), "changed reset results")


if __name__ == "__main__":
    main()
