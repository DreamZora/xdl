"""Pin the original selector addresses; learn only the missing predecessor codes."""
from collections import Counter, defaultdict
import json
from pathlib import Path

from frames import check, parse
from readback import reject
import pins
import tiles


def codebook(groups):
    scope, profiles, locate, lut = tiles.derive()
    offsets = {}
    for name, sources in profiles.items():
        choices, = {tuple(sorted(values)) for values in sources.values()}
        offsets[name] = choices
    check(sum(map(len, offsets.values())) == 42, "field widths")
    known = {}
    for name, sources in profiles.items():
        for src, values in sources.items():
            known[name, src] = tuple(values[p] for p in offsets[name])
    buckets = defaultdict(lambda: defaultdict(set))
    records = Counter()
    for names in groups.values():
        for design in names:
            image = parse((Path("/images")/design).read_bytes(), design.split("/")[0])
            text = (Path("/plans")/design).read_text()
            for x, y, name, src in tiles.endpoints(text, profiles, records):
                base = locate(f"x{x}y{y}z0")[0]
                positions = [base+p for p in offsets[name]]
                check(lut.isdisjoint(positions), "selector overlaps table")
                code = tuple(pins.at(image, p) for p in positions)
                if (name, src) in known:
                    check(code == known[name, src], "changed calibration")
                    records["original"] += 1
                else:
                    buckets[name, src][code].add((x, y))
                    records["other"] += 1
    check((records["original"], records["other"]) == (393, 2901), "scope")
    stats = defaultdict(Counter)
    rows = []
    for (name, src), results in sorted(buckets.items()):
        if len(results) != 1:
            stats[name]["contradictory"] += 1
            continue
        ((code, sites),) = results.items()
        if len(sites) < 2:
            stats[name]["one_location"] += 1
            continue
        stats[name]["added"] += 1
        rows.append([name, src, code])
    with Path("/learn/codes.json").open("x") as out:
        json.dump(rows, out)
    total = sum(stats.values(), Counter())
    return dict(scope=scope, observations=records, distinct=total, by_destination=stats)


def codes(profiles):
    original = {(name, src) for name, options in profiles.items() for src in options}
    for name, src, bits in json.loads(Path("/learned/codes.json").read_bytes()):
        choices = profiles[name]
        positions = sorted(next(iter(choices.values())))
        check(tuple(src) not in choices and set(bits) <= {0, 1}, "ambiguous new driver")
        choices[tuple(src)] = dict(zip(positions, bits, strict=True))
    return original


def extend(profiles):
    extension = Path("/learned/extensions.json")
    if extension.exists():
        for name, offset, values in json.loads(extension.read_bytes()):
            check(len(values) == len(profiles[name]), "missing code")
            for src, value in values:
                fields = profiles[name][tuple(src)]
                check(value in (0, 1) and offset not in fields, "duplicate field")
                fields[offset] = value


def predict(groups):
    _, profiles, locate, lut = tiles.derive()
    original = codes(profiles)
    previous = {k: sorted(next(iter(v.values()))) for k, v in profiles.items()}
    extend(profiles)
    report = {}
    for group, names in groups.items():
        stats = report[group] = Counter()
        for design in names:
            text = (Path("/plans")/design).read_text()
            query = []
            used = set()
            for x, y, name, src in tiles.endpoints(text, profiles, stats):
                stats["total"] += 1
                options = profiles[name]
                if src not in options:
                    stats["unknown"] += 1
                    continue
                label = "old" if (name, src) in original else "added"
                stats[label] += 1
                base = locate(f"x{x}y{y}z0")[0]
                order = previous[name] + sorted(options[src].keys()-set(previous[name]))
                positions = [base+p for p in order]
                check(lut.isdisjoint(positions) and used.isdisjoint(positions), "collision")
                used.update(positions)
                expected = [options[src][p-base] for p in positions]
                candidates = [[values[p-base] for p in positions] for values in options.values()]
                query.append([label, name, positions, expected, candidates, len(previous[name])])
            stats["bits"] += len(used)
            with (Path("/predict")/(design.replace("/", "-")+".json")).open("x") as f:
                json.dump(query, f)
    return report


def same_code(actual, expected):
    check(len(actual) == len(expected), "field width")
    check(actual == expected, "field value")


def verify(groups):
    import transport

    first = groups["serial"][0]
    template = transport.template((Path("/images")/first).read_bytes())
    report = dict(groups={}, first={}, controls=[], total=Counter(bits=0, wrong=0))
    index = 0
    for group, names in groups.items():
        stats = report["groups"][group] = Counter()
        for design in names:
            query = json.loads((Path("/predict")/(design.replace("/", "-")+".json")).read_text())
            raw = (Path("/images")/design).read_bytes()
            project = design.split("/")[0]
            image = parse(raw, project)
            top = "yadan_blink" if project == "hand_blink" else project
            points = []
            for label, name, positions, expected, candidates, old_width in query:
                actual = [pins.at(image, p) for p in positions]
                points.extend(zip(positions, expected, actual, strict=True))
                if len(actual) > old_width:
                    stats["new_bits"] += len(actual)-old_width
                    stats["old_errors"] += sum(a != b for a,b in zip(actual[:old_width], expected))
                errors = sum(a != b for a, b in zip(expected, actual, strict=True))
                stats[label+"_bits"] += len(actual)
                stats[label+"_wrong"] += errors
                stats[label+"_fields"] += 1
                report["total"]["wrong"] += errors
                if errors:
                    stats[label+"_failed"] += 1
                    report["first"].setdefault(group, dict(design=design, destination=name,
                                                           kind=label, wrong_bits=errors))
                    continue
                matches = candidates.count(actual)
                check(matches >= 1, "unregistered prediction")
                stats[label+("_unique" if matches == 1 else "_ambiguous")] += 1
                if len(actual) > old_width:
                    prior = [c for c in candidates if c[:old_width] == actual[:old_width]]
                    if len(prior) > 1 and matches == 1:
                        stats["resolved"] += 1
                        if "substitution" not in report:
                            other = next(c for c in prior if c != actual)
                            report["substitution"] = reject("field value", same_code, other, expected)
                            same_code(actual, expected)
                            check(candidates.count(actual) == 1, "ambiguous restore")
                if not report["controls"] and label == "added" and len(set(map(tuple, candidates))) > 1:
                    other = next(x for x in candidates if x != actual)
                    report["controls"] = [
                        reject("field value", same_code, actual, [1-actual[0], *actual[1:]]),
                        reject("field value", same_code, actual, other),
                        reject("field width", same_code, actual, actual[:-1])]
                    same_code(actual, expected)
            report["total"]["bits"] += len(points)
            with (Path("/inspect")/f"{index}.json").open("x") as out:
                json.dump(points, out)
            with (Path("/inspect")/f"{index}.toml").open("x") as out:
                out.write(Path("/part").read_text()+"\n"+transport.envelope(raw, template, top))
            if design == groups["hand"][0]:
                with Path("/inspect/wrong-top.toml").open("x") as out:
                    out.write(Path("/part").read_text()+"\n"+transport.envelope(raw, template, project))
            index += 1
    check(index == (84 if "new_hand" in groups else 60) and report["controls"], "control coverage")
    return report


if __name__ == "__main__":
    groups = json.loads(Path("/cases.json").read_bytes())
    if Path("/learn").exists():
        result = codebook(groups)
    elif Path("/images").exists():
        result = verify(groups)
    else:
        result = predict(groups)
    print(json.dumps(result, indent=2))
