"""Disprove a route attribution only at a previously observed source state."""
from collections import Counter
import json
from pathlib import Path
import re

from audit import BASE, TRAIN, fit, sample
import graph
from frames import check, Difference
import pins
import sites


def samples():
    for group, positions in (("adjacent", sites.TRAIN), ("far", sites.TEST), ("boundary", sites.BOUNDARIES)):
        for position in positions:
            root = Path("/") / group / position
            yield group, position, BASE, root / "first", root / "inverse"
    for position in ("x1y56z1", "x2y56z0", "x1y55z0"):
        for order in ("2453", "3524", "4235", "5342"):
            root = Path("/moves") / position / order
            yield "moves", position, order, root / "0962", root / "F69D"


def extend(fabric):
    # Keep all graph identities but only materialize the outgoing lists
    # queried by these routes. The complete graph was checked by controls().
    nodes, rows = fabric
    requested = set()
    for _, _, _, original, inverse in samples():
        for root in (original, inverse):
            text = (root/"td/design.pnl").read_text()
            requested.update(t.replace(".", "_", 1) for t in re.findall(r"^\s*x[^,\s]+,([^;\s]+);$", text, re.M))
    with Path("/full.dmp").open() as lines:
        for line in lines:
            key, _, rest = line.partition(":")
            if key in requested and key in nodes:
                rows[key] = tuple(rest.split())


def pair(position, order, first, inverse, pads, fabric):
    site = re.fullmatch(r"x(\d+)y(\d+)z(\d+)", position).groups()

    def case(root, table):
        log = (root/"td.log").read_text(errors="replace")
        count, = re.findall(r"Init pips completely, net num: 6, pip num: (\d+)", log)
        return pins.observe(root, order, table, pads, fabric,
                            pip_count=int(count), pair_count=int(count)+13, site=site)

    a, b = case(first, pins.TABLE), case(inverse, 0xFFFF ^ pins.TABLE)
    check(a.routes == b.routes and a.pinned == b.pinned and a.hardware == b.hardware and a.sdf == b.sdf,
          "physical change")
    changed = pins.changes(a.data, b.data)
    check(len(changed) == 16, "truth count")
    return a, changed


def states(case, targets):
    result = {}
    for pin, route in case.routes.items():
        if pin == "zero":
            check(not any(dst in targets for _, dst in route), "constant overlap")
            continue
        for (_, src), (_, dst) in zip(route, route[1:-1]):
            if dst in targets:
                check(dst not in result, "shared input")
                result[dst] = src
    return result


def reject(fields, case, flip=None):
    selected = states(case, set().union(*fields.values()))
    wrong, unknown = set(), set()
    for bit, models in fields.items():
        actual = pins.at(case.data, bit) ^ int(flip == bit)
        for dst, values in models.items():
            prediction = values.get(selected.get(dst))
            if prediction is None:
                unknown.add((bit, dst))
            elif prediction != actual:
                wrong.add((bit, dst))
    return wrong, unknown


def main():
    _, _, _, pads, fabric = pins.controls()
    train = {k: sample("/train", k, pads, fabric) for k in TRAIN}
    base = train[BASE]
    changed = set().union(*(pins.changes(base.data, case.data) for case in train.values()))
    fields, _, _ = fit(train, changed)
    check(len(fields) == 59 and reject(fields, base) == (set(), set()), "training")
    witness = min(fields)
    check(reject(fields, base, witness)[0] == {(witness, d) for d in fields[witness]}, "injection")
    extend(fabric)
    report = dict(candidates=sum(map(len, fields.values())), pairs=[], eliminated=[], excluded=[])
    remaining = {bit: set(models) for bit, models in fields.items()}
    for group, position, order, first, inverse in samples():
        entry = dict(group=group, position=position, pads=order)
        try:
            case, changed = pair(position, order, first, inverse, pads, fabric)
            check(changed.isdisjoint(fields), "logic overlap")
            wrong, unknown = reject(fields, case)
        except Difference as err:
            report["excluded"].append(dict(entry, reason=str(err)))
            continue
        disproved = sum(dst in remaining[bit] for bit, dst in wrong)
        for bit, dst in wrong:
            remaining[bit].discard(dst)
        report["pairs"].append(dict(entry, unknown=len(unknown), contradicted=len(wrong),
                                    first_rejections=disproved,
                                    surviving=dict(Counter(map(len, remaining.values())))))
        if disproved:
            report["eliminated"].append(dict(entry, count=disproved))
    restored = sample("/moves", "restore", pads, fabric)
    check(restored == base and reject(fields, restored) == (set(), set()), "restore")
    report["restored"] = True
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
