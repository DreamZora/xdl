"""Separate observations of sampled paths from controls on unseen compositions."""
from collections import Counter, defaultdict
from itertools import chain, product
import json
from pathlib import Path
import re

from audit import BASE, TRAIN, RESERVED, fit, sample
from frames import check, Difference
from native import names, decode, trace
import pins
import projection
from readback import reject
import same


def paths(train, additional=None):
    # Use actual directed adjacency, never swapped endpoints. Each pair is
    # backed by a checked spelling in the original report.
    beginnings, endings, segments, next_hop, known = {}, {}, {}, defaultdict(set), set()
    for order, case in train.items():
        text = (Path("/train") / order / "td/design.pnl").read_text()
        for pin, pad in zip("abcd", order, strict=True):
            begin, end = same.route_span(text, pin)
            lines = text[begin:end].splitlines()
            values = tuple(t for _, t in case.routes[pin][:-1])
            known.add(values)
            check(beginnings.setdefault(values[0], (pad, lines[0])) == (pad, lines[0]), "start")
            check(endings.setdefault(pin, (values[-1], lines[-1])) == (values[-1], lines[-1]), "end")
            for a, b, line in zip(values[:-1], values[1:], lines[1:-1], strict=True):
                check(segments.setdefault((a, b), line) == line, "ambiguous span")
                next_hop[a].add(b)
    if additional:
        for (src, dst), line in additional.items():
            check((src, dst) not in segments, "old connection")
            segments[src, dst] = line
            next_hop[src].add(dst)

    def extend(route):
        yield route
        for nxt in sorted(next_hop[route[-1]]):
            if nxt not in route:
                yield from extend(route + (nxt,))

    choices = {pin: [] for pin in "abcd"}
    for root in sorted(beginnings):
        for route in extend((root,)):
            for pin, (end, _) in endings.items():
                if route[-1] == end:
                    choices[pin].append(route)

    def route_text(pin, route):
        return "\n".join([beginnings[route[0]][1],
                          *(segments[pair] for pair in zip(route, route[1:])), endings[pin][1]])

    if not additional:
        check(len(segments) == 37 and len(known) == 20 and sum(map(len, choices.values())) == 22, "inventory")
    for combo in product(*choices.values()):
        if len(set(chain.from_iterable(combo))) < sum(map(len, combo)):
            continue
        order = "".join(beginnings[r[0]][0] for r in combo)
        yield order, combo, [route_text(p, r) for p, r in zip("abcd", combo, strict=True)], bool(set(combo) - known)


def export(root, label, order, routes):
    location = (Path("/held") if order in RESERVED else Path("/train")) / order
    text = (location / "td/design.pnl").read_text()
    for pin, route in zip("abcd", routes, strict=True):
        start, stop = same.route_span(text, pin)
        text = text[:start] + route + text[stop:]
    for ext, content in [(".pnl", text), (".adc", (location / "truth.adc").read_text())]:
        with (root / (label+ext)).open("x") as f:
            f.write(content)
    return text


def prepare(label, order, routes, selected, hops, template):
    root = Path("/out")
    export(root, label, order, routes)
    subset(root, label, selected, hops, template)


def subset(root, label, selected, hops, template):
    head, *edges = template.split("[[switches]]")
    check(len(edges) == len(hops)+1, "complete data")
    active = [edges[i] for i, (dst, src) in enumerate(hops) if selected.get(dst) == src]
    check(len(active) == len(selected), "missing conductor")
    targets = [(label, active)]
    if label == "c00":
        targets.extend([("cut", active[1:]), ("restore", active)])
    for name, chosen in targets:
        folder = root / name
        folder.mkdir()
        with (folder / "device.toml").open("x") as f:
            f.write("[[switches]]".join([head, *chosen, edges[-1]]))


def replay(label, order, text, selected, combo, train, fields, logic, base, wires, hops, survivors, initial):
    td = Path("/reencoded") / label
    same.equivalent((td / "td/check.pnl").read_text(), text)
    vendor = pins.payload((td / "td/design.bit").read_bytes())
    log = (td / "td.log").read_text(errors="replace")
    count, = re.findall(r"Init pips completely, net num: 6, pip num: (\d+)", log)
    check(int(count) + 13 == len(re.findall(r"^\s*x[^,\s]+,[^;\s]+;$", text, re.M)), "route count")
    for bit, possibilities in fields.items():
        for dst, values in possibilities.items():
            if values.get(selected.get(dst)) != pins.at(vendor, bit):
                survivors[bit].discard(dst)
    disagreement, wrong, unseen = 0, 0, 0
    for bit, candidates in fields.items():
        values = {options.get(selected.get(dst)) for dst, options in candidates.items()}
        if None in values:
            unseen += 1
        elif len(values) != 1:
            disagreement += 1
        else:
            wrong += int(values.pop() != pins.at(vendor, bit))
    delta = pins.changes(base.data, vendor)
    result = dict(disagreement=disagreement, wrong=wrong, unseen=unseen,
                  extra=len(delta - fields.keys()), changed=len(delta))
    folder = Path("/native") / label / "delivery"
    if not folder.exists():
        return dict(result, native="rejected")
    raw = (folder / "image.bit").read_bytes()
    data = projection.frames(raw)
    result["native_delta"] = len(delta ^ pins.changes(data, initial))
    result["measured_differences"] = len(pins.changes(data, vendor) & fields.keys())
    if label == "c00":
        next_path = (Path("/prepared") / "c01.pnl").read_text()
        wrong_pin = next(pin for pin in "abcd"
                         if text[slice(*same.route_span(text, pin))] != next_path[slice(*same.route_span(next_path, pin))])
        start, end = same.route_span(text, wrong_pin)
        other = next_path[slice(*same.route_span(next_path, wrong_pin))]
        reject("TD changed a connection or property", same.equivalent, text, text[:start] + other + text[end:])
        check(0 not in fields and 0 not in logic, "independent control")
        altered = [bytearray(d) for d in data]
        altered[0][0] ^= 128
        reject("unexplained bit", decode, altered, train, fields, logic, order, pins.TABLE)
    try:
        decoded = decode(data, train, fields, logic, order, pins.TABLE)
        trace(folder, wires, hops, order, pins.TABLE, decoded)
        check(decoded == {pin: tuple(wires[w] for w in path)
                          for pin, path in zip("abcd", combo, strict=True)}, "wrong path")
    except Difference as error:
        return dict(result, native=str(error))
    return dict(result, native="replayed")


def main():
    _, logic, _, pads, fabric = pins.controls()
    train = {k: sample("/train", k, pads, fabric) for k in TRAIN}
    base = train[BASE]
    changed = set().union(*(pins.changes(base.data, case.data) for case in train.values()))
    fields, _, _ = fit(train, changed)
    survivors = {bit: set(models) for bit, models in fields.items()}
    wires, hops = names(train)
    report = {}
    prepare_only = Path("/out").exists()
    if prepare_only:
        template = Path("/device.toml").read_text()
    else:
        initial = projection.frames(Path("/original/image.bit").read_bytes())
    for i, (order, combo, routes, new) in enumerate(paths(train)):
        label = f"c{i:02}"
        selected = {dst: src for path in combo for src, dst in zip(path, path[1:])}
        row = report[label] = dict(pads=order, new_path=new)
        if prepare_only:
            prepare(label, order, routes, selected, hops, template)
        else:
            text = (Path("/prepared") / (label+".pnl")).read_text()
            folder = Path("/reencoded") / label
            log = (folder / "td.log").read_text(errors="replace")
            check("ERROR:" not in log and "WARNING:" not in log and "Warning:" not in log
                  and "Init pips completely, net num: 6," in log, "diagnostics")
            row.update(replay(label, order, text, selected, combo, train, fields, logic, base,
                              wires, hops, survivors, initial))
    check(len(report) == 64 and sum(r["new_path"] for r in report.values()) == 16, "combination count")
    result = dict(cases=report)
    if not prepare_only:
        result["remaining"] = dict(Counter(map(len, survivors.values())))
        result["observed_bits"] = len(fields)
        result["outcomes"] = dict(Counter(c["native"] for c in report.values()))
        check(not Path("/native/cut/delivery").exists(), "cut should be rejected")
        restored = Path("/native/restore/delivery/image.bit").read_bytes()
        check(restored == Path("/native/c00/delivery/image.bit").read_bytes(), "restore")
        result["restored"] = True
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
