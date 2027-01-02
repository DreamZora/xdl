"""Build a private observation model from calibration only, then replay actual bytes."""
import json
from pathlib import Path

from audit import BASE, RESERVED, TRAIN, drivers, sample
import pins
import projection
from frames import check
from readback import reject


def names(train):
    boundaries = {}
    for label, case in train.items():
        order = label.split(":")[-1]
        for pin, number in zip("abcd", order, strict=True):
            route = case.routes[pin]
            for vertex, name in [(route[0][1], "abcd"[int(number) - 2]), (route[-2][1], "x"+pin)]:
                check(boundaries.setdefault(vertex, name) == name, "boundary alias")
    check(len(set(boundaries.values())) == len(boundaries) == 8, "boundary count")
    hops = set().union(*(drivers(case).items() for case in train.values()))
    for wire in sorted({v for edge in hops for v in edge} - boundaries.keys()):
        boundaries[wire] = f"w{len(boundaries)}"
    return boundaries, sorted(hops)


def levels(fields, dst, src):
    return {bit: models[dst][src] for bit, models in sorted(fields.items()) if dst in models}


def model(train, fields):
    projection.model()
    root = Path("/model")
    scaffold, *switches = (root / "device.toml").read_text().split("[[switches]]")
    header = scaffold.replace("single fixed route", "fixed output only, input hops unknown")
    header = header.replace("sdf-local-r1", "observed-graph-r1")
    wires, hops = names(train)
    extra = sorted(w for w in wires.values() if w.startswith("w"))
    header = header.replace('"xd", "z"]', '"xd", "z", ' + json.dumps(extra)[1:])
    # The default is observable only if *all* candidate drivers are idle in
    # the same run. Complementary choices can have opposite per-sink idles.
    ones = []
    required = []
    for bit, models in sorted(fields.items()):
        idle = {pins.at(case.data, bit) for case in train.values()
                if models.keys().isdisjoint(drivers(case))}
        check(len(idle) <= 1, "inconsistent joint idle observations")
        if not idle:
            required.append(bit)
        if idle == {1}:
            ones.append(bit)
    header = header.replace("ones = []", "ones = "+json.dumps(ones))
    records = {}
    for i, (dst, src) in enumerate(hops):
        writes = [f"{{bit={bit},value={json.dumps(bool(value))}}}"
                  for bit, value in levels(fields, dst, src).items()]
        records[i] = (f'[[switches]]\nname="s{i}"\nfrom="{wires[src]}"\nto="{wires[dst]}"\n'
                      f'writes=[{", ".join(writes)}]\n')
    for package in ("full", "cut"):
        folder = root / package
        folder.mkdir()
        with (folder / "device.toml").open("x") as f:
            f.write(header)
            for i, text in records.items():
                if package == "full" or wires[hops[i][1]] != "a":
                    f.write(text)
            f.write("[[switches]]" + switches[-1])
    return dict(wires=len(wires), edges=len(hops), idle_high=len(ones), required=len(required))


def trials():
    for order in sorted(TRAIN + list(RESERVED)):
        yield order, order, pins.TABLE
    for order in RESERVED:
        yield "edit-"+order, order, 0x8963
    yield "cut", BASE, pins.TABLE
    yield "restore", BASE, pins.TABLE


def decode(data, train, fields, logic, order, table):
    wires, hops = names(train)
    # Decide from the measured codes which predecessors are possible on
    # *reached* destinations. No layout file participates in this walk.
    predecessors = {}
    for dst, src in hops:
        writes = levels(fields, dst, src)
        if all(pins.at(data, bit) == value for bit, value in writes.items()):
            predecessors.setdefault(wires[dst], []).append(wires[src])
    routes = {}
    for pin, pad in zip("abcd", order, strict=True):
        path = ["x"+pin]
        while path[-1] not in ("a", "b", "c", "d"):
            prev = predecessors.get(path[-1], [])
            check(len(prev) == 1 and prev[0] not in path, "predecessor")
            path.append(prev[0])
        check(path[-1] == "abcd"[int(pad) - 2], "pad order")
        routes[pin] = tuple(reversed(path))
    active = {wire for route in routes.values() for wire in route[1:]}
    for bit, models in fields.items():
        if not any(wires[dst] in active for dst in models):
            idle = {pins.at(case.data, bit) for case in train.values()
                    if models.keys().isdisjoint(drivers(case))}
            check(idle == {pins.at(data, bit)}, "unobserved joint idle")
    mask = sum(pins.at(data, bit) << i for i, bit in enumerate(logic))
    check(mask == table, "truth")
    for vector in range(16):
        key = sum(((vector >> "abcd".index(routes[pin][0])) & 1) << i
                  for i, pin in enumerate("abcd"))
        expected = sum(((vector >> (int(n) - 2)) & 1) << i for i, n in enumerate(order))
        check((mask >> key) & 1 == (table >> expected) & 1, "output")
    check(sum(int.from_bytes(frame, "big").bit_count() for frame in data)
          == sum(pins.at(data, pos) for pos in fields) + table.bit_count(), "unexplained bit")
    return routes


def trace(folder, wires, hops, order, table, decoded):
    layout = json.loads((folder / "layout.json").read_bytes())
    cells = json.loads((folder / "circuit.json").read_bytes())["cells"]
    report = json.loads((folder / "report.json").read_bytes())
    check(report["implementation"] == "native" and report["timing"] == "not_verified"
          and report["board"] == "not_run" and report["unknown_switch_delays"] == report["switches"]-1,
          "unmeasured switches")
    bindings = report["device_bindings"]
    actual = bindings["wires"]
    edges = {(edge["from"], edge["index"]): edge for edge in bindings["switches"]}
    check(len(cells) == 6, "cell count")
    lut, = [c for c in cells if c["kind"] == "lut"]
    check(lut["params"] == [(table >> i) & 1 for i in range(16)], "function")
    for cell, site in zip(cells, layout["sites"], strict=True):
        place = bindings["sites"][site]
        if cell["kind"] == "input":
            pin = cell["name"]
            check(place["pad"] == order["abcd".index(pin)], "physical input")
            net = cell["outputs"]["O"]
            check(net == lut["inputs"]["I" + str("abcd".index(pin))], "logical input")
            used = [edges[tuple(edge)] for edge in layout["routes"][str(net)]]
            route = decoded[pin]
            check(len(used) == len(route)-1, "path length")
            for a, b, edge in zip(route[:-1], route[1:], used, strict=True):
                check((actual[edge["from"]], actual[edge["to"]]) == (a, b), "delivery path")
                dst, src = hops[int(edge["name"][1:])]
                check((wires[src], wires[dst]) == (a, b), "physical path")
        elif cell["kind"] == "output":
            check(place["pad"] == "10" and cell["inputs"]["I"] == lut["outputs"]["O"], "output")
        else:
            check(place["name"] == "function", "table placement")


def check_native(train, fields, logic, pads, fabric):
    wires, hops = names(train)
    cases = dict(train)
    cases.update({k: sample("/held", k, pads, fabric) for k in RESERVED})
    reference = {order: {pin: tuple(wires[t] for _, t in case.routes[pin][:-1])
                         for pin in "abcd"} for order, case in cases.items()}
    check(len({frozenset(drivers(c).items()) for c in cases.values()}) == len(cases), "unique routing")
    results = {}
    images = {}
    initial = cases[BASE].data
    for name, order, table in trials():
        folder = Path("/native") / name / "delivery"
        if name == "cut":
            check(not folder.exists(), "cut")
            continue
        if not folder.exists():
            results[name] = dict(status="no_delivery")
            continue
        raw = (folder / "image.bit").read_bytes()
        data = projection.frames(raw)
        decoded = decode(data, train, fields, logic, order, table)
        trace(folder, wires, hops, order, table, decoded)
        candidate = cases[order]
        if table != pins.TABLE:
            candidate = sample("/edit", order, pads, fabric, table)
        same = [p for p in "abcd" if reference[order][p] == decoded[p]]
        unseen = [p for p in "abcd" if all(paths[p] != decoded[p] for paths in reference.values())]
        diff = pins.changes(data, candidate.data)
        if name == BASE:
            reference_data = data
            def corrupt(bit):
                altered = list(data)
                i, offset = divmod(bit, 3904)
                changed = bytearray(altered[i])
                changed[offset // 8] ^= 128 >> (offset % 8)
                altered[i] = bytes(changed)
                return altered

            controls = []
            for bit, reason in [(logic[0], "truth"), (0, "unexplained bit")]:
                controls.append(reject(reason, decode, corrupt(bit), train, fields, logic, order, table))
            # Drop one check at a reached input with a known unique predecessor.
            src = decoded["a"][-2]
            dst, prev = next((d, s) for d, s in hops if wires[d] == "xa" and wires[s] == src)
            bit = min(levels(fields, dst, prev))
            controls.append(reject("predecessor", decode, corrupt(bit), train, fields, logic, order, table))
        residual = pins.changes(reference_data, data) ^ pins.changes(initial, candidate.data)
        check(residual <= fields.keys(), "unexpected differential")
        if len(same) == 4:
            check(not residual, "same route, different frame delta")
        check(diff.isdisjoint(set(logic) | fields.keys()) or len(same) < 4, "wrong measured bits")
        if name == "restore":
            check(images[BASE] == raw, "native restore")
        if table != pins.TABLE:
            check(pins.changes(data, projection.frames(images[order])) == {logic[0], logic[-1]}, "native edit")
        images[name] = raw
        results[name] = dict(status="replayed", same_paths=len(same), unseen_paths=len(unseen),
                             differing_fields=len(diff & fields.keys()), frame_delta_errors=len(residual))
        if Path("/export").exists() or Path("/reencoded").exists():
            import same as replay
            text = replay.replace_routes(name, order, decoded, train, wires)
            if Path("/reencoded").exists():
                results[name]["matched_route"] = replay.audit(name, text, data, cases[BASE], reference_data)
    return dict(samples=results, corruptions=controls)
