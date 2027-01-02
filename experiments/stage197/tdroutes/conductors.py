"""Separate spelling aliases from genuinely distinct predecessors without guessing path order."""
from collections import Counter, defaultdict
from itertools import combinations
import json
from pathlib import Path
import re

from frames import check
import sources
import tiles


def edges(text, profiles, *, reverse=False):
    for net in text.split("\n\tnet ")[1:]:
        pairs = [(s.replace(".", "_", 1), d.replace(".", "_", 1))
                 for s, d in re.findall(r"^\s+(x\d+y\d+\.[^,\s]+),(x\d+y\d+\.[^;\s]+);$", net, re.M)]
        if reverse:
            pairs.reverse()
        targets = {d for _, d in pairs}
        for src, dst in pairs:
            x, y, name = tiles.split(dst)
            if name not in profiles or not tiles.tile(x, y):
                continue
            sx, sy, label = tiles.split(src)
            key = (sx-x, sy-y, label)
            if key in profiles[name]:
                yield (x, y, name, key), (src, dst, targets)


def inventory(groups, profiles):
    requested = set()
    for group in groups.values():
        for design in group:
            text = (Path("/plans")/design).read_text()
            for _, (src, dst, _) in edges(text, profiles):
                requested.update((src, dst))
    for template in [Path("/train"), Path("/inputs/calibrate")]:
        for plan in template.glob("*/td/design.pnl" if template.name == "train" else "*.pnl"):
            for _, (_, dst, _) in edges(plan.read_text(), profiles):
                requested.add(dst)
    names = set()
    incoming = defaultdict(list)
    with Path("/full.dmp").open() as f:
        for line in f:
            src, colon, rest = line.partition(":")
            if not colon or not src.startswith("x"):
                continue
            names.add(src)
            for dst in rest.split():
                if dst in requested:
                    incoming[dst].append(src)
    check(len(names) == 649774, "graph coverage")
    return names, incoming


def possible(src, targets, names, row):
    return [node for node in row if node in targets and (src not in names or src == node)]


def observations(group, profiles, names, incoming, counters, controls):
    for design in group:
        text = (Path("/plans")/design).read_text()
        lookup = dict(edges(text, profiles))
        check(lookup == dict(edges(text, profiles, reverse=True)), "branch order")
        for x, y, name, source in tiles.endpoints(text, profiles, Counter()):
            if source not in profiles[name]:
                continue
            src, dst, targets = lookup[x, y, name, source]
            row = incoming[dst]
            choices = possible(src, targets, names, row)
            value = None
            if len(choices) == 1:
                counters["one_edge"] += 1
                node, = choices
                at, bt, label = tiles.split(node)
                value = (at-x, bt-y, label)
                if not controls and src == node and dst not in incoming[node]:
                    check(possible(src, targets-{node}, names, row) == [], "deleted driver")
                    check(possible(dst, targets, names, incoming[node]) == [], "reverse")
                    check(possible(src, targets, names, row+[node]) == [node, node], "parallel")
                    check(possible(src, set(reversed(sorted(targets))), names, row) == choices, "restore")
                    controls.extend(["deleted", "reversed", "parallel", "restored"])
            else:
                counters["missing" if not choices else
                         "parallel" if len(set(choices)) == 1 else "multiple"] += 1
            yield design, (x, y), name, source, value


def fit(groups, profiles, names, incoming, report):
    records = report["training"] = Counter()
    evidence = defaultdict(set)
    for _, _, name, src, value in observations(groups["training"], profiles, names, incoming,
                                               records, report["controls"]):
        if value is not None:
            evidence[name, src].add(value)
    # Single-table paths were already checked hop-by-hop. Only their
    # immediate predecessors can identify a local exit spelling.
    for template in [Path("/train"), Path("/inputs/calibrate")]:
        plans = template.glob("*/td/design.pnl" if template.name == "train" else "*.pnl")
        for plan in plans:
            text = plan.read_text()
            for (x, y, name, source), (src, dst, targets) in edges(text, profiles):
                choices = possible(src, targets, names, incoming[dst])
                if len(choices) == 1:
                    a, b, label = tiles.split(choices[0])
                    evidence[name, source].add((a-x, b-y, label))
    known = {}
    for name, mapping in profiles.items():
        for key in mapping:
            items = evidence[name, key]
            if len(items) == 1:
                known[name, key], = items
            records["known" if len(items) == 1 else "conflicting" if items else "unseen"] += 1
    for name, mapping in profiles.items():
        pairs = report["same_code_pairs"]
        for a, b in combinations(mapping, 2):
            if mapping[a] != mapping[b]:
                continue
            if (name, a) not in known or (name, b) not in known:
                pairs["unknown"] += 1
            else:
                pairs["same" if known[name, a] == known[name, b] else "different"] += 1
    check(sum(report["same_code_pairs"].values()) == 32, "pairs")
    sources_by_exit = defaultdict(set)
    for (_, src), values in evidence.items():
        sources_by_exit[src].update(values)
    return known, sources_by_exit


def at_site(x, y, name, source, exits, incoming):
    row = incoming[f"x{x}y{y}_{name}"]
    possible = []
    for a, b, label in exits.get(source, ()):
        copies = row.count(f"x{x+a}y{y+b}_{label}")
        possible.extend([(a, b, label)] * copies)
    return possible[0] if len(possible) == 1 else None


def compare_site(actual, predicted, stats):
    if actual is None:
        stats["unknown_reference"] += 1
    elif predicted is None:
        stats["abstained"] += 1
    elif actual == predicted:
        stats["correct"] += 1
    else:
        stats["wrong"] += 1


def main():
    groups = json.loads(Path("/cases.json").read_bytes())
    _, profiles, _, _ = tiles.derive()
    sources.codes(profiles)
    sources.extend(profiles)
    names, incoming = inventory(groups, profiles)
    report = dict(controls=[], same_code_pairs=Counter())
    details = []
    known, exits = fit(groups, profiles, names, incoming, report)
    by_site = report["by_site"] = {}
    old_failures = report["old_failures"] = Counter()
    seen = 0
    for group, expected, ambiguous in (("held",4816,819), ("fresh",1412,215)):
        counters = report[group] = Counter()
        scores = by_site[group] = Counter()
        for design in groups[group]:
            records = observations([design], profiles, names, incoming, counters, report["controls"])
            fields = json.loads((Path("/frozen")/(design.replace("/", "-")+".json")).read_bytes())
            bits = json.loads((Path("/checked")/f"{seen}.json").read_bytes())
            seen += 1
            image = {p: level for p, _, level in bits}
            for (_, (x, y), name, src, observed), (_, dst, pos, _, choices, _) in zip(records, fields, strict=True):
                check(name == dst, "destination")
                actual = [image[p] for p in pos]
                matches = [key for key, code in zip(profiles[name], choices, strict=True) if code == actual]
                check(src in matches, "actual source")
                predicted = known.get((name, src))
                restricted = at_site(x, y, name, src, exits, incoming)
                compare_site(observed, restricted, scores)
                counters["compared"] += 1
                if predicted is None or observed is None:
                    counters["unresolved"] += 1
                elif observed != predicted:
                    counters["contradiction"] += 1
                    compare_site(observed, restricted, old_failures)
                    def count(node):
                        a, b, label = node
                        return incoming[f"x{x}y{y}_{name}"].count(f"x{x+a}y{y+b}_{label}")
                    details.append(dict(design=design, tile=(x, y), target=name, source=src,
                                        actual=observed, predicted=predicted, actual_edges=count(observed),
                                        predicted_edges=count(predicted)))
                if len(matches) == 1:
                    continue
                counters["ambiguous"] += 1
                located = {at_site(x, y, name, key, exits, incoming) for key in matches}
                if None in located or observed is None:
                    scores["unknown_alias"] += 1
                elif located == {observed}:
                    scores["same_conductor"] += 1
                else:
                    scores["different"] += 1
                candidates = {known.get((name, key)) for key in matches}
                if None in candidates or observed is None:
                    counters["insufficient"] += 1
                elif candidates == {observed}:
                    counters["same_conductor"] += 1
                else:
                    counters["still_distinct"] += 1
        check(counters["compared"] == expected and counters["ambiguous"] == ambiguous, "original scope")
    check(report["controls"] and seen == 84, "coverage")
    check(len(details) == 14, "lost boundary counterexamples")
    if "boundary" in groups:
        scores = by_site["boundary"] = Counter()
        check(len(groups["boundary"]) == 24, "new group")
        examples = observations(groups["boundary"], profiles, names, incoming, Counter(), report["controls"])
        for _, (x, y), name, source, observed in examples:
            current = at_site(x, y, name, source, exits, incoming)
            compare_site(observed, current, scores)
    with Path("/diagnosis/details.json").open("x") as f:
        json.dump(details, f)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
