"""Discriminate selectors by combining only audited exits and directed neighbors."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import re

from audit import TRAIN, sample, BASE
import branches
from frames import check
import pins
import same


def new_connections(train, rows):
    aliases = defaultdict(set)
    targets = set()
    seen = set()
    for case in train.values():
        for pin in "abcd":
            path = case.routes[pin]
            for (_, src), (alias, dst) in zip(path, path[1:-1]):
                check(rows[src].count(dst) == 1, "unobserved hop")
                aliases[src].add(alias)
                targets.add(dst)
                seen.add((src, dst))
    extra = {}
    missing = []
    for src in sorted(aliases):
        for dst in sorted(targets):
            if (src, dst) in seen or rows[src].count(dst) != 1:
                continue
            options = [alias for alias in aliases[src] if alias.split("_")[0] == dst.split("_")[0]]
            if len(options) != 1:
                missing.append((src,dst))
                continue
            start = options[0].replace("_", ".", 1)
            finish = dst.replace("_", ".", 1)
            extra[src, dst] = f"\t\t\t{start},{finish};"
    check(len(extra) == 7 and len(missing) == 1, "candidate coverage")
    return extra


def groups(train, rows):
    extra = new_connections(train, rows)
    single = {edge: [] for edge in extra}
    triples = []
    counts = Counter()
    for order, combo, routes, _ in branches.paths(train, extra):
        links = {(a,b) for p in combo for a,b in zip(p,p[1:])}
        additions = links & extra.keys()
        counts[len(additions)] += 1
        if len(additions) == 1:
            edge, = additions
            single[edge].append((order,combo,routes))
        if len(additions) == 3:
            triples.append((order,combo,routes))
    check(counts == {0:64,1:118,2:74,3:16}, "new graph inventory")
    for i, choices in enumerate(single.values()):
        check(len(choices) > 1, "no reserve sample")
        yield f"cal{i}", choices[0]
        yield f"hold{i}", choices[-1]
    for i, trial in enumerate(triples):
        yield f"join{i:02}", trial
    original = train[BASE].routes
    combo = tuple(tuple(b for _, b in original[pin][:-1]) for pin in "abcd")
    pnl = Path("/train/2345/td/design.pnl").read_text()
    yield "restore", (BASE, combo, [pnl[slice(*same.route_span(pnl, pin))] for pin in "abcd"])


def verify(label, text, directory):
    work = directory / label
    check(json.loads((work / "sample.json").read_text())["steps"][0]["exit_code"] == 0, "TD exit")
    log = (work / "td.log").read_text(errors="replace")
    check("ERROR:" not in log and "WARNING:" not in log and "Warning:" not in log, "route diagnostics")
    count, = re.findall(r"Init pips completely, net num: 6, pip num: (\d+)", log)
    check(int(count) + 13 == len(re.findall(r"^\s*x[^,\s]+,[^;\s]+;$", text, re.M)), "pair count")
    same.equivalent((work / "td/check.pnl").read_text(), text)
    return pins.payload((work / "td/design.bit").read_bytes())


def generate(train, fabric, root):
    targets = {}
    for label, (order, combo, routes) in groups(train, fabric[1]):
        dest = root / ("calibrate" if label.startswith("cal") else "evaluate")
        dest.mkdir(exist_ok=True)
        branches.export(dest, label, order, routes)
        targets[label] = dict(pads=order, hops=sum(len(path)-1 for path in combo))
    check(len(targets) == 31, "case count")
    return targets


def derive(train, pads, fabric, logic):
    from dataclasses import replace
    from audit import fit
    from frames import Difference
    import transfer

    cases = dict(groups(train, fabric[1]))
    base = train[BASE]
    previous = set().union(*(pins.changes(base.data, case.data) for case in train.values()))
    fields, _, _ = fit(train, previous)
    transfer.extend(fabric)
    checked = 0
    for _, site, order, first, second in transfer.samples():
        try:
            case, changed = transfer.pair(site, order, first, second, pads, fabric)
            check(changed.isdisjoint(previous), "logic overlap")
            wrong, _ = transfer.reject(fields, case)
        except Difference as err:
            check(str(err) == "directed hop", "new relocation failure")
            continue
        checked += 1
        for bit, dst in wrong:
            del fields[bit][dst]
    check(checked == 18 and Counter(map(len, fields.values())) == {1:39, 2:20}, "previous controls")
    expanded = dict(train)
    for label, (order, combo, routes) in cases.items():
        if not label.startswith("cal"):
            continue
        text = (Path("/inputs/calibrate") / (label+".pnl")).read_text()
        image = verify(label, text, Path("/calibration"))
        paths = {}
        for pin, path, lines in zip("abcd", combo, routes, strict=True):
            check(text[slice(*same.route_span(text,pin))] == lines, "wrong requested path")
            paths[pin] = tuple((s.replace(".","_",1), d.replace(".","_",1))
                               for s,d in (line.strip().rstrip(";").split(",") for line in lines.splitlines()))
            check(tuple(d for _,d in paths[pin][:-1]) == path, "target chain")
        expanded[label+":"+order] = replace(base, data=image, routes=paths)

    changed = set().union(*(pins.changes(base.data, case.data) for case in expanded.values()))
    check(changed.isdisjoint(logic), "LUT overlap")
    inferred, _, _ = fit(expanded, changed)
    for bit, prior in fields.items():
        inferred[bit] = {dst: options for dst, options in inferred[bit].items() if dst in prior}
    report = dict(original=len(previous), extra=len(changed-previous), verified_pairs=checked,
                  original_masks=dict(Counter(len(inferred[k]) for k in previous)),
                  extra_masks=dict(Counter(len(inferred[k]) for k in changed-previous)))
    if not all(inferred.values()):
        report["blocked"] = "unexplained bits"
        return report, cases, expanded, inferred
    if Path("/turns").exists():
        import turn
        report["turn"] = turn.discriminate(train,pads,fabric,inferred,verify)
    return report, cases, expanded, inferred


def calibrate(train, pads, fabric, logic):
    import native

    report, cases, expanded, inferred = derive(train, pads, fabric, logic)
    if "blocked" in report:
        return report
    base = train[BASE]
    changed = inferred.keys()
    wires, hops = native.names(expanded)
    check(len(hops) == 44, "hop inventory")
    prepare = Path("/model").exists()
    if prepare:
        report["structure"] = native.model(expanded, inferred)
        template = Path("/model/full/device.toml").read_text()
    else:
        import projection
        from readback import reject
        initial = projection.frames(Path("/native/restore/delivery/image.bit").read_bytes())
    runs = report["trials"] = {}
    for label, (order, combo, routes) in cases.items():
        choices = {dst:src for path in combo for src,dst in zip(path,path[1:])}
        check(len(choices) == sum(len(p)-1 for p in combo), "shared driver")
        if prepare:
            branches.subset(Path("/model"), label, choices, hops, template)
        runs[label] = dict(pads=order)
        if prepare:
            continue
        calibration = label.startswith("cal")
        source = Path("/inputs") / ("calibrate" if calibration else "evaluate")
        text = (source / (label+".pnl")).read_text()
        for pin, route in zip("abcd", routes, strict=True):
            check(text[slice(*same.route_span(text,pin))] == route, "requested route")
        td = verify(label, text, Path("/calibration" if calibration else "/vendor"))
        if label == "restore":
            check(td == base.data, "unchanged baseline")
        folder = Path("/native") / label / "delivery"
        data = projection.frames((folder/"image.bit").read_bytes())
        decoded = native.decode(data, expanded, inferred, logic, order, pins.TABLE)
        native.trace(folder, wires, hops, order, pins.TABLE, decoded)
        wanted = {pin: tuple(wires[w] for w in path) for pin, path in zip("abcd", combo, strict=True)}
        check(decoded == wanted, "route changed")
        delta = pins.changes(td, base.data)
        actual = pins.changes(data, initial)
        residual = pins.changes(td,data) & changed
        missing = len(delta-changed)
        wrong = len(actual ^ delta)
        runs[label].update(differences=wrong, outside=missing, absolute_errors=len(residual),
                           changed=len(delta), matched=not (wrong or residual))
        if label == "hold0":
            reject("route differential", same.same_delta, actual ^ {min(changed)}, delta)
            other = (source / "hold1.pnl").read_text()
            reject("TD changed a connection or property", same.equivalent, text, other)
            raw = bytearray((folder/"image.bit").read_bytes())
            raw[-5] ^= 1
            reject("CRC 1258", projection.frames, raw)
    if not prepare:
        report["verified"] = all(x["matched"] for x in runs.values())
    return report


def main():
    _, logic, _, pads, fabric = pins.controls()
    train = {key: sample("/train", key, pads, fabric) for key in TRAIN}
    if Path("/inputs").exists():
        result = calibrate(train,pads,fabric,logic)
    elif Path("/turn").exists():
        import turn
        result, _ = turn.collect(train,pads,fabric,Path("/out"))
    else:
        result = generate(train, fabric, Path("/out"))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
