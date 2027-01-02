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


def main():
    _, _, _, pads, fabric = pins.controls()
    train = {key: sample("/train", key, pads, fabric) for key in TRAIN}
    print(json.dumps(generate(train, fabric, Path("/out")), indent=2))


if __name__ == "__main__":
    main()
