"""Read actual TD and native payloads against the prior codebook before checking placements."""
from copy import deepcopy
from pathlib import Path
import json
import sys
import tomllib

import feedback
import gaps
import logic
from fanout import flip
from frames import check, parse
from paths import analyze, extend
from pins import at, changes
from projection import frames
from readback import reject
from tiles import split
from trees import edges
from workloads import truth


def read_pass(image, src, writes):
    mask = {"a":0xaaaa, "b":0xcccc, "c":0xf0f0, "d":0xff00}
    axis = split(src)[2][0]
    check(truth(image, list(writes)) == mask[axis], "pass truth")
    return {p:at(image,p) for p in writes}


def decode(plan, image, profiles, locate):
    """Use every observed code of the requested destination, not just chosen site arcs."""
    links = {}
    values = {}
    for dst, chain in plan["paths"].items():
        node = dst
        walked = []
        while node not in plan["signals"]:
            check(node not in walked and node in plan["choices"], "unreachable driver")
            walked.append(node)
            if node in plan["passes"]:
                fields = read_pass(image, *plan["passes"][node])
            else:
                x, y, name = split(node)
                base = locate(f"x{x}y{y}z0")[0]
                codebook = profiles[name]
                bits = next(iter(codebook.values()))
                observed = {p:at(image, base+p) for p in bits}
                check(sum(row == observed for row in codebook.values()) == 1, "selector code")
                fields = {base+p:v for p,v in observed.items()}
            items = [src for src, row in plan["choices"][node].items() if row == fields]
            check(len(items) == 1, "no unique predecessor")
            src, = items
            check(links.setdefault(node, src) == src, "driver contention")
            values.update(fields)
            node = src
        check(node == plan["target"][dst][2], "driver mismatch")
        check(walked == chain, "different route")
    check(links.keys() == plan["active"].keys(), "missing segment")
    return links, values


def actual(folder, report, pairs, plan, decoded):
    table = report["device_bindings"]
    wires = table["wires"]
    layout = json.loads((folder/"layout.json").read_bytes())
    switches = {(s["from"], s["index"]):s for s in table["switches"]}
    routes = {}
    for net, items in layout["routes"].items():
        for src, index in items:
            s = switches[src,index]
            if not s["name"].startswith("hop"):
                continue
            dst = wires[s["to"]]
            check(dst not in routes and not s["invert"], "duplicate or inverted segment")
            if dst in plan["passes"]:
                pool = "pass_"+dst
                check(s["claims"] == {pool:1} and table["pools"][pool] == 1, "pass occupancy")
            routes[dst] = (wires[src], int(net))
    check(routes.keys() == decoded.keys(), "route selection")
    # Validate both ends: physical output wire -> actual net -> addressed terminal.
    outputs = {}
    terminals = {}
    for cell, site in pairs.values():
        mapping = table["modes"][site["mode"]]["ports"]
        for pin, net in cell["outputs"].items():
            wire = site["pins"][mapping[pin]]
            check(wire not in outputs, "two output drivers")
            outputs[wire] = net
        for pin, net in cell["inputs"].items():
            physical = mapping[pin]
            wire = site["pins"][physical]
            if wire in plan["paths"]:
                check(wire not in terminals, "repeated sink")
                terminals[wire] = (site["resources"][0], physical, net)
    check(terminals.keys() == plan["paths"].keys(), "missing terminal")
    for dst, path in plan["paths"].items():
        label, pin, _, wire = plan["target"][dst]
        net = outputs[wire]
        check(terminals[dst] == (label,pin,net), "terminal binding")
        for target in path:
            source = decoded[target]
            check(routes[target] == (plan["signals"].get(source, source), net), "wrong circuit net")
    return len({net for _, net in routes.values()})


def faults(plan, raw, profiles, locate):
    def test(path, data):
        return decode(path, data, profiles, locate)

    dst = min(plan["paths"])
    src, field = plan["active"][dst]
    wrong = deepcopy(plan)
    wrong["choices"][dst]["extra"] = field
    image = frames(raw)
    results = [reject("no unique predecessor", test, wrong, image)]
    missing = deepcopy(plan)
    del missing["choices"][dst][src]
    results.append(reject("no unique predecessor", test, missing, image))
    # Choose a single-bit corruption for which no calibration source is legal.
    x, y, name = split(dst)
    base = locate(f"x{x}y{y}z0")[0]
    bit = next(p for p in field if all({base+k:v for k,v in row.items()} !=
                                       (field | {p:1-field[p]}) for row in profiles[name].values()))
    results.append(reject("selector code", test, plan, flip(raw, bit)))
    for node in sorted(plan["active"].keys() & plan["passes"].keys()):
        driver, row = plan["passes"][node]
        results.append(reject("pass truth", read_pass, flip(raw, next(iter(row))), driver, row))
    check(test(plan,image)[0][dst] == src, "restored edge")
    return results


def compare(result):
    table = tomllib.loads(Path("/before/device.toml").read_text())
    text = Path("/divider.pnl").read_text()
    profiles, locate = gaps.install()
    expanded = "--passes" in sys.argv
    plan, inventory = analyze(table, text, profiles, locate, expanded)
    result["scope"] = inventory
    controls = {w["bit"] for s in table["sites"]+table["switches"] for w in s["writes"]}
    fields = json.loads(Path("/fields.json").read_bytes())
    reference = parse(Path("/reference.bit").read_bytes(), "yadan_blink")
    for src, row in plan["passes"].values():
        read_pass(reference, src, row)
    if expanded:
        pilot, _ = analyze(table, text, profiles, locate)
        check(pilot["paths"].items() <= plan["paths"].items() and
              pilot["active"].items() <= plan["active"].items(), "lost original paths")
        check(len(plan["paths"]) == 71 and inventory["routed_passes"] == 12, "expanded endpoint scope")
        result["pass_tables_read"] = len(plan["passes"])
        result["retained"] = len(pilot["paths"])
    if Path("/extended.json").exists():
        plan, result["scope"] = extend(table, text, profiles, locate, plan)
        result["retained"] = result["scope"]["expansion"]["retained"]
    if Path("/targeted.json").exists():
        import targeted
        plan, result["scope"] = targeted.expand(table, text, profiles, locate, plan)
        result["retained"] = result["scope"]["targeted"]["retained"]
    hand, _, _ = feedback.read("hand", locate, fields)
    signature = [c.tables for c in feedback.chain(hand)]
    check(len(controls) == 936 and len(reference) == 1259, "control scope")
    for case in ("base", "all", "restore"):
        row = result["cases"][case] = {}
        root = Path("/runs", case, "delivery")
        raw = (root/"image.bit").read_bytes()
        image = frames(raw)
        vendor = Path("/vendor",case)
        target_text = (vendor/"check.pnl").read_text()
        vendor_data = parse((vendor/"design.bit").read_bytes(), "yadan_blink")
        check(all(edges(part) == edges(ref) for part, ref in zip(
            target_text.split("\n\tnet ")[1:], text.split("\n\tnet ")[1:], strict=True)
            if not ref.startswith("clk_dup_1\n")), "changed non-clock network")
        if case == "base":
            check(reference == vendor_data, "original changed")
            initial = raw
            before = image
        connections, values = decode(plan,image,profiles,locate)
        check(decode(plan,vendor_data,profiles,locate) == (connections, values), "different TD route")
        previous = frames(Path("/before-runs", case, "delivery/image.bit").read_bytes())
        new_fields = set(values)
        check(len(values) == result["scope"]["selected_bits"] and controls.isdisjoint(new_fields), "field alias")
        check(changes(image,previous) == {p for p,v in values.items() if v}, "extra or missing write")
        row.update(new_fields=len(values), new_ones=sum(values.values()), steps=len(connections),
                   absolute=len(controls | new_fields), wrong=sum(
                       at(image,p)!=at(vendor_data,p) for p in controls | new_fields))
        check(not row["wrong"], "wrong configuration")
        delta = changes(image,before)
        check(delta == changes(vendor_data,reference), "changed frame delta")
        check(len(delta) == (47 if case == "all" else 0), "changed clock extent")
        row["changed"] = len(delta)
        cells, coverage = feedback.project(target_text,image,locate,fields)
        check(coverage["bits"] == 816, "table coverage")
        for lamp in (0,1):
            check(not feedback.replay(cells,"count","xumi$sys$release",signature,lamp), "physical state")
        placed, _, report = logic.read(root)
        logic.full(placed, feedback.chain(cells), 0)
        row["actual_nets"] = actual(root, report, placed, plan, connections)
        row["circuit_states"] = row["physical_states"] = 2*feedback.STATES
        row["unknown_switch_delays"] = report["unknown_switch_delays"]
        if case == "base":
            identity = report["data_sha256"]
            result["rejected"] = faults(plan,raw,profiles,locate)
        check(identity == report["data_sha256"], "package change")
        if case == "restore":
            check(raw == initial, "different restored image")
    result["restored"] = True


if __name__ == "__main__":
    summary = dict(revision=Path("/runs/revision.txt").read_text().strip(),
                   board="not_run", timing="not_verified", cases={})
    try:
        compare(summary)
    finally:
        print(json.dumps(summary,indent=2))
