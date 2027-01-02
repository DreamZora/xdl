"""Check a free router against the independent, complete local route enumeration."""
from collections import Counter, defaultdict
import json
from pathlib import Path

import branches
import native
import pins
import projection
import same
import selection
from audit import BASE, TRAIN, sample
from frames import check
from readback import reject


def enumerate_paths(train, fabric, wires, hops):
    additions = selection.new_connections(train, fabric[1])
    index = {(s, d): i for i, (d, s) in enumerate(hops)}
    extra = {index[pair] for pair in additions}
    cases = defaultdict(dict)
    for order, combo, routes, _ in branches.paths(train, additions):
        path = tuple(tuple(wires[w] for w in route) for route in combo)
        active = {index[pair] for route in combo for pair in zip(route, route[1:])}
        check(path not in cases[order], "nonunique spelling")
        cases[order][path] = (active, routes)
    check(len(cases) == 24 and sum(map(len, cases.values())) == 272, "feasible combinations")
    return cases, extra


def plan(cases, extra):
    result = {}
    absent = []
    for name, order, table in native.trials():
        result[name] = dict(pads=order, table=table, graph="cut" if name == "cut" else "full",
                            legal=0 if name == "cut" else len(cases[order]))
    for order, options in sorted(cases.items()):
        choices = []
        for i in range(44):
            remaining = [edges for edges, _ in options.values() if i not in edges]
            if 0 < len(remaining) < len(options):
                choices.append((sum(edges.isdisjoint(extra) for edges in remaining), -len(remaining), i))
        if choices:
            old, count, i = min(choices)
            result["outage-"+order] = dict(pads=order, table=pins.TABLE, graph=f"without-{i}",
                                         legal=-count, old_legal=old, removed=i)
        else:
            absent.append(order)
    return dict(trials=result, no_outage=absent)


def remove_one(root, index):
    head, *edges = (root/"full/device.toml").read_text().split("[[switches]]")
    check(len(edges) == 45 and edges[index].startswith(f'\nname="s{index}"\n'), "edge identity")
    del edges[index]
    dest = root/f"without-{index}"
    dest.mkdir()
    with (dest/"device.toml").open("x") as f:
        f.write("[[switches]]".join([head, *edges]))


def source(name, order, routes):
    if name.startswith("edit-") or name == "restore":
        location = Path("/edit")/("restore" if name == "restore" else order)
    else:
        location = Path("/train" if order in TRAIN else "/held")/order
    text = (location/"td/design.pnl").read_text()
    for pin, route in zip("abcd", routes, strict=True):
        i, j = same.route_span(text, pin)
        text = text[:i] + route + text[j:]
    if Path("/export").exists():
        for ext, content in [(".pnl", text), (".adc", (location/"truth.adc").read_text())]:
            with (Path("/export")/(name+ext)).open("x") as f:
                f.write(content)
    return text


def corrupt(data, bit):
    block, offset = divmod(bit, 3904)
    out = list(data)
    frame = bytearray(out[block])
    frame[offset//8] ^= 128 >> (offset%8)
    out[block] = bytes(frame)
    return out


def audit(report, cases, extra, train, expanded, fields, logic, wires, hops):
    initial = projection.frames(Path("/reference/image.bit").read_bytes())
    original = native.decode(initial, expanded, fields, logic, BASE, pins.TABLE)
    for p in "abcd":
        check(original[p] == tuple(wires[w] for _, w in train[BASE].routes[p][:-1]), "reference route")
    check(pins.changes(initial, train[BASE].data).isdisjoint(fields.keys() | set(logic)),
          "reference values")
    verify = Path("/vendor").exists()
    selected = {}
    for name, row in report["trials"].items():
        folder = Path("/native")/name/"delivery"
        if not folder.exists():
            log = (folder.parent/"stderr.log").read_text()
            check("E_IMPLEMENT" in log, "unexpected rejection")
            row["status"] = "cut" if name == "cut" else "rejected"
            continue
        check(name != "cut", "disconnected pad")
        order, table = row["pads"], row["table"]
        raw = (folder/"image.bit").read_bytes()
        data = projection.frames(raw)
        decode = lambda value: native.decode(value, expanded, fields, logic, order, table)
        if name == BASE:
            report["controls"] = [
                reject("truth", decode, corrupt(data, logic[0])),
                reject("unexplained bit", decode, corrupt(data, 0)),
                reject("CRC 1258", projection.frames, raw[:-5]+bytes([raw[-5]^1])+raw[-4:])]
        decoded = decode(data)
        native.trace(folder, wires, hops, order, table, decoded)
        path = tuple(decoded[pin] for pin in "abcd")
        active, routes = cases[order][path]
        check(row.get("removed") not in active, "outage not enforced")
        row.update(new_edges=len(active & extra), used=len(active), status="decoded")
        if "removed" in row:
            row["rerouted"] = selected.get(order) != path if order in selected else None
        elif name.startswith("edit-") and order in selected:
            check(selected[order] == path, "truth edit rerouted")
            previous = projection.frames((folder.parents[1]/order/"delivery/image.bit").read_bytes())
            check(pins.changes(data, previous) == {logic[0], logic[-1]}, "truth edit")
        elif name == "restore":
            check(raw == (folder.parents[1]/BASE/"delivery/image.bit").read_bytes(), "restore")
        else:
            selected[name] = path
        text = source(name, order, routes)
        if name == BASE:
            i, j = same.route_span(text, "a")
            report["controls"].append(reject("TD changed a connection or property",
                                             same.equivalent, text, text[:i]+text[j:]))
        if verify:
            vendor = selection.verify(name, text, Path("/vendor"))
            expected = pins.changes(vendor, train[BASE].data)
            residual = pins.changes(data, initial) ^ expected
            absolute = pins.changes(data, vendor) & (fields.keys() | set(logic))
            row.update(changed=len(expected), delta_errors=len(residual), wrong_values=len(absolute),
                       status="mismatch" if residual or absolute else "matched")
    report["outcomes"] = dict(Counter(row["status"] for row in report["trials"].values()))
    if verify:
        report["verified"] = (not report["no_outage"] and report["outcomes"] == {"cut": 1, "matched": 53})


def main():
    _, logic, _, pads, fabric = pins.controls()
    train = {order: sample("/train", order, pads, fabric) for order in TRAIN}
    _, _, expanded, fields = selection.derive(train, pads, fabric, logic)
    check(len(fields) == 68 and all(len(v) == 1 for v in fields.values()), "selector identity")
    wires, hops = native.names(expanded)
    check(len(hops) == 44, "hop count")
    cases, extra = enumerate_paths(train, fabric, wires, hops)
    report = plan(cases, extra)
    if Path("/model").exists():
        report["structure"] = native.model(expanded, fields)
        for index in sorted({r["removed"] for r in report["trials"].values() if "removed" in r}):
            remove_one(Path("/model"), index)
    else:
        audit(report, cases, extra, train, expanded, fields, logic, wires, hops)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
