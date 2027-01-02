"""Read only archived TD runs. Report counts, not vendor tables or data."""
from collections import Counter, defaultdict
from itertools import permutations
import json
from pathlib import Path
import re

import graph
import pins
from frames import check
from readback import reject

BASE = "2345"
RESERVED = ("2453", "3524", "4235", "5342")
TRAIN = sorted(set(map("".join, permutations(BASE))) - set(RESERVED))


def sample(folder, order, pads, fabric, table=pins.TABLE):
    root = Path(folder) / order
    log = (root / "td.log").read_text(errors="replace")
    count, = re.findall(r"Init pips completely, net num: 6, pip num: (\d+)", log)
    # For this topology the PNL lists thirteen more pairs than TD reports
    # as programmable transitions. This is a cross-check, not a PIP map.
    check(order == "restore" or sorted(order) == list(BASE), "permutation")
    return pins.observe(root, BASE if order == "restore" else order, table, pads, fabric,
                        pip_count=int(count), pair_count=int(count) + 13)


def drivers(case):
    """Follow the resource graph across the end of each physical span."""
    selected = {}
    for pin in "abcd":
        route = case.routes[pin]
        for (_, src), (_, dst) in zip(route, route[1:-1]):
            check(dst not in selected, "two drivers")
            selected[dst] = src
    return selected


def fit(cases, addresses):
    # The predicate for an observed bit may be a single arc, its inverse,
    # or a set of source choices for one sink. Keep *all* compatible models.
    train = list(cases.values())
    inputs = [drivers(case) for case in train]
    sinks = sorted(set().union(*inputs))
    fields = {}
    single = Counter()
    selectors = Counter()
    for bit in addresses:
        levels = [pins.at(case.data, bit) for case in train]
        models = {}
        arcs = set()
        for dst in sinks:
            choices = {}
            for row, value in zip(inputs, levels, strict=True):
                src = row.get(dst)
                if choices.setdefault(src, value) != value:
                    break
            else:
                models[dst] = choices
                for origin in choices:
                    if origin is not None and all(choices[origin] != val
                                                  for src, val in choices.items() if src != origin):
                        arcs.add((origin, dst))
        single[len(arcs)] += 1
        selectors[len(models)] += 1
        fields[bit] = models
    return fields, dict(single), dict(selectors)


def compare(case, base, fields, seen, paths):
    selected = drivers(case)
    changed = pins.changes(base.data, case.data)
    known = {}
    uncertain = Counter()
    for bit, models in fields.items():
        possible = {levels.get(selected.get(dst)) for dst, levels in models.items()}
        if not possible:
            uncertain["no_model"] += 1
        elif None in possible:
            uncertain["unseen"] += 1
        elif len(possible) != 1:
            uncertain["disagree"] += 1
        else:
            known[bit] = possible.pop()
    conflicts = sum(pins.at(case.data, bit) != value for bit, value in known.items())
    extra = len(changed - fields.keys())
    missing = set(selected.items()) - seen
    wires = {w for pair in seen for w in pair}
    return dict(unseen_arcs=len(missing), unseen_wires=len({w for edge in missing for w in edge} - wires),
                unseen_paths=sum(case.routes[p] not in paths for p in "abcd"),
                predicted=len(known), wrong=conflicts, unknown=dict(uncertain),
                outside_changes=extra, delta=len(changed), exact=not (conflicts or uncertain or extra))


def main():
    prior, logic, _, pads, fabric = pins.controls()
    train = {order: sample("/train", order, pads, fabric) for order in TRAIN}
    base = train[BASE]
    for name, old in prior.items():
        current = train[pins.ORDERS[name]]
        check(current.routes == old.routes and current.sdf == old.sdf and current.data == old.data,
              "previous routing or payload")
    for case in train.values():
        fixed(case, base)
    changed = set().union(*(pins.changes(base.data, case.data) for case in train.values()))
    check(changed.isdisjoint(logic), "truth changed")
    fields, arcs, sinks = fit(train, changed)
    seen = set().union(*(drivers(case).items() for case in train.values()))
    paths = {case.routes[p] for case in train.values() for p in "abcd"}
    delays = defaultdict(set)
    for case in train.values():
        for pin in "abcd":
            delays[case.routes[pin]].add(case.delays[pin])
    result = dict(calibration=len(train), older_connections=4, directed_hops=len(seen),
                  distinct_paths=len(paths), inconsistent_delay=sum(len(d) > 1 for d in delays.values()),
                  varying_bits=len(changed), single_arc_candidates=arcs, selector_candidates=sinks,
                  overlap_with_lut=0, frames_per_image=len(base.data), hardware="not_run")
    result["fit"] = Counter("exact" if compare(case, base, fields, seen, paths)["exact"]
                            else "incomplete" for case in train.values())
    if Path("/model").exists():
        from native import model
        result["compiled"] = model(train, fields)
    if Path("/held").exists():
        validate(result, train, pads, fabric, fields, seen, paths, logic)
    if Path("/native").exists():
        from native import check_native
        result["native"] = check_native(train, fields, logic, pads, fabric)
    print(json.dumps(result, indent=2))


def fixed(case, base):
    check(case.hardware == base.hardware, "structure")
    for pin in ("zero", "y"):
        check(case.routes[pin] == base.routes[pin], "fixed route")
    for pin in "abcd":
        check(case.routes[pin][-1] == base.routes[pin][-1], "destination")


def validate(result, train, pads, fabric, fields, seen, paths, logic):
    base = train[BASE]
    report = result["reserved"] = {}
    for order in RESERVED:
        case = sample("/held", order, pads, fabric)
        fixed(case, base)
        row = compare(case, base, fields, seen, paths)
        edit = sample("/edit", order, pads, fabric, 0x8963)
        check(edit.routes == case.routes and edit.sdf == case.sdf and case.hardware == edit.hardware,
              "logic edit rerouted")
        check(pins.changes(case.data, edit.data) == {logic[0], logic[15]}, "logic changes")
        for variant, table in [(case, pins.TABLE), (edit, 0x8963)]:
            trace = 0
            for key in range(16):
                address = sum(((key >> (int(n) - 2)) & 1) << i for i, n in enumerate(order))
                trace |= pins.at(variant.data, logic[address]) << key
                check((trace >> key) == (table >> address) & 1, "pad truth")
            row[f"truth_{table:04x}"] = f"{trace:04x}"
        report[order] = row
    restored = sample("/edit", "restore", pads, fabric)
    check(restored == base, "rollback")
    result["restored"] = True
    result["rejected"] = faults(base, fabric, fields)


def faults(base, fabric, fields):
    from dataclasses import replace
    device, rows = fabric
    route = base.routes["a"]
    bad = dict(base.routes, a=route[:-1] + (base.routes["b"][-1],))
    swapped = dict(base.routes, a=base.routes["b"], b=route)
    start, end = route[0][1], route[1][1]
    reduced = dict(rows)
    reduced[start] = tuple(w for w in rows[start] if w != end)
    raw = bytearray(Path("/train/2345/td/design.bit").read_bytes())
    altered = [bytearray(frame) for frame in base.data]
    check(0 not in fields, "control already varied")
    altered[0][0] ^= 128

    def within(data):
        check(not pins.changes(base.data, data) - fields.keys(), "unexplained bit")

    failures = [reject("destination", fixed, replace(base, routes=bad), base),
                reject("destination", fixed, replace(base, routes=swapped), base),
                reject("directed hop", graph.trace, route, reduced, device),
                reject("unexplained bit", within, altered)]
    # Change a command check word, not the sentinel or a payload byte.
    body = raw.index(b"\n\n") + 2
    raw[body + (2 + 16) * 2 + (2 + 4) + 2 + 9] ^= 1
    failures.append(reject("command CRC", pins.payload, bytes(raw)))
    fixed(base, base)
    graph.trace(route, rows, device)
    within(base.data)
    check(pins.payload(Path("/train/2345/td/design.bit").read_bytes()) == base.data, "restore")
    return failures


if __name__ == "__main__":
    main()
