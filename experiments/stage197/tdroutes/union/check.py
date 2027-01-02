"""Recover the seven transfers before consulting native placement or route ordinals."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import tomllib

import edit
import feedback
import logic
import routes
from frames import check, parse
from pins import at, changes
from projection import frames
from readback import reject


REVISION = "d1bfd340b15ad125eb5839a5dc7c19a94eb9c9af30af8b0e79e520d569beb5aa"
CASES = dict(base=[3, 0, "base", 0], zero=[0, 0, "base", 2], clock=[0, 0, "all", 49],
             both=[0, 4194305, "all", 51], one=[1, 4194305, "all", 51],
             single=[1, 0, "base", 2], restore=[3, 0, "restore", 0])


def positions(table):
    """Include the comparator rows even though the site has no constant writes."""
    fixed = {w["bit"] for s in table["sites"] + table["switches"]
             if not s["name"].startswith("hop") for w in s.get("writes", [])}
    mode = table["modes"]["ten"]
    declaration = mode.get("declaration", mode)
    site, = [s for s in table["sites"] if s["name"] == "ten"]
    rows = {site["base"] + p for p in declaration["nodes"][0]["offsets"]}
    check(len(rows) == 16 and rows.isdisjoint(fixed), "comparison footprint")
    return fixed | rows


def arcs(table):
    """Use actual source and sink identities, not an ordinal shared across packages."""
    wires = table["wires"]
    result = {}
    for edge in table["switches"]:
        if not edge["name"].startswith("hop"):
            continue
        src, dst = edge["from"], edge["to"]
        if isinstance(src, int):
            src, dst = wires[src], wires[dst]
        options = result.setdefault(dst, {})
        row = {w["bit"]: int(w["value"]) for w in edge["writes"]}
        check(src not in options and len(row) == len(edge["writes"]) and
              not edge.get("invert", False), "parallel or inverted candidate")
        options[src] = row
    return result


def scope(plan, rows):
    original = tomllib.loads(Path("/before/device.toml").read_text())
    prior = tomllib.loads(Path("/prior.toml").read_text())
    sources = tomllib.loads(Path("/sources.toml").read_text())
    pads = json.loads(Path("/pad-fields.json").read_bytes())
    established = {w["bit"] for s in original["sites"] + original["switches"] for w in s["writes"]}
    lookup = {w["bit"]: int(w["value"]) for s in sources["sites"] for w in s["writes"]
              if w["bit"] not in established}
    levels = {p: level for group in pads.values() for p, level in group}
    controls = established | lookup.keys() | levels.keys()
    check((len(established), len(lookup), len(levels), len(controls)) == (936, 26, 18, 980)
          and controls == positions(prior), "control groups")
    check(list(rows) == prior["modes"]["ten"]["nodes"][0]["offsets"], "comparison addresses")

    previous = arcs(prior)
    receivers = {wire for s in prior["sites"] for wire in s["pins"].values()} & previous.keys()
    check(len(receivers) == 73 and receivers <= plan["paths"].keys() and
          {n for dst in receivers for n in plan["paths"][dst]} == previous.keys(), "lost prior path")
    check(len(previous) == 185 and sum(map(len, previous.values())) == 311, "prior candidate count")
    check(plan["choices"].keys() == plan["active"].keys(), "candidate scope")
    candidates = {}
    values = {}
    for dst, (source, field) in plan["active"].items():
        check(field and controls.isdisjoint(field) and values.keys().isdisjoint(field), "field overlap")
        values.update(field)
        options = candidates[dst] = {}
        for src, code in plan["choices"][dst].items():
            wire = plan["signals"].get(src, src)
            check(wire not in options and code.keys() == field.keys() and code not in options.values(),
                  "indistinguishable candidate")
            options[wire] = code
        check(plan["choices"][dst][source] == field and previous.get(dst, {}).items() <= options.items(),
              "changed candidate")
    old = {p for options in previous.values() for code in options.values() for p in code}
    check(len(old) == 1947, "prior selector footprint")
    return controls, lookup | levels, previous, old, receivers, candidates, values


def vendor(name):
    folder = Path("/vendor", name)
    log = (folder/"td.log").read_text(errors="replace").lower()
    check(json.loads((folder/"sample.json").read_bytes())["steps"][0]["exit_code"] == 0 and
          all(word not in log for word in ("error:", "warning:")), "TD status")
    design = (folder/"td/check.pnl").read_text()
    check(design[design.index("Pnl Version:"):] == Path("/reference", name+".pnl").read_text(),
          "changed placement")
    return parse((folder/"td/design.bit").read_bytes(), "yadan_blink"), design


def faults(folder, receipt, pairs, plan, links, receivers):
    table = receipt["device_bindings"]
    swapped = deepcopy(pairs)
    terminals = {}
    for cell, site in swapped.values():
        ports = table["modes"][site["mode"]]["ports"]
        for pin, net in cell["inputs"].items():
            physical = ports[pin]
            wire = site["pins"][physical]
            if wire in plan["paths"]:
                terminals[wire] = (site, physical, net)
    first = min(terminals.keys() - receivers or terminals)
    a, p, net = terminals[first]
    second = next(dst for dst, (site, _, other) in terminals.items() if site != a and net != other)
    b, q, _ = terminals[second]
    a["pins"][p], b["pins"][q] = second, first
    errors = [reject("terminal binding", routes.actual, folder, receipt, swapped, plan, links)]

    layout = json.loads((folder/"layout.json").read_bytes())
    switches = {(s["from"], s["index"]): s for s in table["switches"]}
    items, pair = next((items, pair) for items in layout["routes"].values() for pair in items
                       if table["wires"][switches[tuple(pair)]["to"]] == first)
    items.remove(pair)
    with TemporaryDirectory(dir="/tmp") as tmp:
        Path(tmp, "layout.json").write_text(json.dumps(layout))
        errors.append(reject("route selection", routes.actual, Path(tmp), receipt, pairs, plan, links))
    return errors


def extra_bit(name, folder, table, active, raw, decode):
    """Pin down the one newly observed bit; the earlier result must fail the new decoder."""
    from fanout import flip
    earlier = Path("/earlier_union", name, "delivery")
    before = json.loads((earlier/"report.json").read_bytes())["device_bindings"]
    original = (earlier/"image.bit").read_bytes()
    check(positions(before) == positions(table) and
          json.loads((earlier/"layout.json").read_bytes()) == json.loads((folder/"layout.json").read_bytes()),
          "moved endpoint or route")
    old = arcs(before)
    new = arcs(table)
    check(old.keys() == new.keys() and len(old) == 239, "different destinations")
    missing = []
    for dst, drivers in old.items():
        check(drivers.keys() == new[dst].keys(), "different physical drivers")
        for src, bits in drivers.items():
            word = new[dst][src]
            check(bits.items() <= word.items(), "previous code changed")
            missing.extend(word.keys() - bits.keys())
    p, = missing
    check(active.get(p) == 1 and changes(frames(raw), frames(original)) == {p}, "extra bit")
    reject("unrecognized or duplicate selector", decode, frames(original))
    reject("unrecognized or duplicate selector", decode, flip(raw, p))
    return p


def verify(report, plan, profiles, locate, decode):
    """Use the union decoder (including its trained profiles) on both independent inputs."""
    production = Path("/production")
    check((production/"revision.txt").read_text().strip() == REVISION, "Actions program")
    check(list(json.loads(Path("/cases.json").read_bytes()).items()) == list(CASES.items()), "case identity")
    status = json.loads((production/"status.json").read_bytes())
    check(status == dict(dict.fromkeys(CASES, "delivered"), open="E_IMPLEMENT",
                         conflict="E_IMPLEMENT", busy="E_IMPLEMENT"), "native outcomes")
    report.update(revision=REVISION, status_check=True, board="not_run", timing="not_verified", cases={})
    rows = locate("x3y2z1")
    controls, fixed, prior, old, receivers, candidates, values = scope(plan, rows)
    points = controls | values.keys()
    added = values.keys() - old
    original = frames(Path("/first/image.bit").read_bytes())
    fields = json.loads(Path("/fields.json").read_bytes())
    hand, _, _ = feedback.read("hand", locate, fields)
    signature = [c.tables for c in feedback.chain(hand)]
    recovered = {}
    for name, (key, init, clock, count) in CASES.items():
        raw = (production/name/"delivery/image.bit").read_bytes()
        image = frames(raw)
        previous = frames(Path("/previous", name, "delivery/image.bit").read_bytes())
        actual, design = vendor(name)
        check(len(image) == len(previous) == len(actual) == 1259, "frame extent")
        links, data = decode(image)
        check((links, data) == decode(actual), "TD route")
        check(data == values and links == {dst: src for dst, (src, _) in plan["active"].items()},
              "active route")
        for dst, options in prior.items():
            matches = [src for src, code in options.items() if all(at(previous, p) == v for p, v in code.items())]
            check(matches == [plan["signals"].get(links[dst], links[dst])], "changed prior source")
        check(changes(image, previous) == {p for p in added if data[p]}, "prior transfer difference")
        check(all(at(image, p) == v for p, v in (fixed | data).items()), "configuration value")
        wrong = sum(at(image, p) != at(actual, p) for p in points)
        check(not wrong, "TD configuration")
        check(sum(int.from_bytes(row, "big").bit_count() for row in image) == sum(at(image, p) for p in points),
              "outside footprint")
        if name == "base":
            first, baseline, old_base, td_base = raw, image, previous, actual
            check(changes(image, original) == {p for p, v in (fixed | data).items() if v}, "base difference")
        delta = changes(image, baseline)
        check(delta == changes(actual, td_base) == changes(previous, old_base) and len(delta) == count,
              "payload difference")
        if name == "restore":
            check(raw == first, "byte restoration")
        edit.check_row(image, rows, key)
        cells, coverage = feedback.project(design, image, locate, fields)
        check(coverage["bits"] == 816, "table coverage")
        terminal = 5_996_927 + 1024*key
        for lamp in (0, 1):
            check(not feedback.replay(cells, "count", "xumi$sys$release", signature, lamp, terminal, init),
                  "physical state")
        recovered[name] = raw, links, feedback.chain(cells), init, terminal
        report["cases"][name] = dict(absolute=len(points), previous=len(controls | old), added=len(added),
                                     wrong=wrong, changed=len(delta), key=key, init=init, clock=clock,
                                     receivers=len(plan["paths"]), steps=len(links), route_bits=len(data),
                                     states=2*feedback.STATES)

    extension = []
    for name, (raw, links, chain, init, terminal) in recovered.items():
        folder = production/name/"delivery"
        pairs, transfer, receipt = logic.read(folder)
        table = receipt["device_bindings"]
        check(transfer == raw and positions(table) == controls and arcs(table) == candidates,
              "native package coverage")
        nets = routes.actual(folder, receipt, pairs, plan, links)
        logic.full(pairs, chain, init, terminal)
        if Path("/earlier_union").exists():
            extension.append(extra_bit(name, folder, table, values, raw, decode))
        if name == "base":
            identity = receipt["data_sha256"]
            report["assignment_faults"] = faults(folder, receipt, pairs, plan, links, receivers)
            check(routes.actual(folder, receipt, pairs, plan, links) == nets, "assignment restoration")
        check(receipt["data_sha256"] == identity, "package changed")
        report["cases"][name].update(mapping=receipt["mapping"], nets=nets, circuit_states=2*feedback.STATES)
    if extension:
        check(len(extension) == len(CASES) and len(set(extension)) == 1, "inconsistent new bit")
        report["extension"] = dict(added=1, retained=len(points)-1, layouts_unchanged=len(extension),
                                   earlier_rejected=len(extension), corrupt_rejected=len(extension))
    report["restored"] = True
