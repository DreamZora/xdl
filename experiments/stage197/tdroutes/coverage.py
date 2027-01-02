"""Count every explicit logic-grid destination; infer only repeatable, disjoint fields."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import re

from frames import check, parse
from readback import reject
from separate import window, extract, WIDTH
import sources
import tiles
import pins


def category(name):
    if re.fullmatch("[abcd][0-7]", name):
        return "table_pin"
    if re.fullmatch("local[0-9]+", name):
        return "local"
    return "other"


def records(design, totals):
    text = (Path("/plans")/design).read_text()
    incoming = defaultdict(list)
    for raw in re.findall(r"^\s+(x[^,;\s]+,x[^,;\s]+);$", text, re.M):
        totals["explicit"] += 1
        source, dest = (tiles.split(x.replace(".", "_", 1)) for x in raw.split(","))
        x, y, name = dest
        if not tiles.tile(x, y):
            totals["outside_grid"] += 1
            continue
        if not re.fullmatch(r"\w+", name):
            totals["site"] += 1
            continue
        sx, sy, label = source
        incoming[dest].append((sx-x, sy-y, label))
    for (x, y, name), values in sorted(incoming.items()):
        totals["destinations"] += 1
        totals["duplicates"] += len(values)-1
        if len(set(values)) > 1:
            totals["multiple"] += 1
            continue
        yield x, y, name, values[0]


def reserve(profiles, locate, lut):
    anchors = [locate(f"x{x}y{y}z0")[0] for x in range(1, 40) for y in range(1, 71) if tiles.tile(x, y)]
    origin = locate("x1y56z0")[0]
    fixed = {p-origin for pairs in json.loads(Path("/controls.json").read_text()).values()
             for p, _ in pairs}
    fixed.update(p-origin for group in json.loads(Path("/constants.json").read_text()).values()
                 for val in group.values() for p in val["positions"])
    selector = {d for choices in profiles.values() for d in next(iter(choices.values()))}
    check(len(selector) == 96, "old selectors")
    check(fixed.isdisjoint(selector), "previous fields overlap")
    reserved = {base+d for base in anchors for d in selector | fixed}
    check(len(reserved) == len(anchors)*len(selector | fixed) and lut.isdisjoint(reserved),
          "known footprint")
    return anchors, reserved | lut


def candidates(samples, mask, order, stats):
    # Eliminate each location that changes while the driver is fixed, even
    # on single-site sources not admitted to the final lookup table.
    repeated = {}
    for source, rows in samples.items():
        if len({xy for _, xy, _ in rows}) >= 3 and len({n for n, _, _ in rows}) >= 2:
            repeated[source] = rows[0][2]
        for _, _, values in rows[1:]:
            mask &= ~(values ^ rows[0][2])
    if len(repeated) < 2:
        stats["insufficient_sources"] += 1
        return
    union = 0
    common = mask
    for bits in repeated.values():
        union |= bits
        common &= bits
    mask &= union & ~common
    if not mask:
        stats["no_stable_field"] += 1
    while mask:
        bit = mask & -mask
        mask ^= bit
        yield order[bit.bit_length()-1], [(src, int(bool(bits & bit))) for src, bits in repeated.items()]


def free(offset, anchors, reserved):
    return all(0 <= base+offset < WIDTH*1259 and base+offset not in reserved for base in anchors)


def train(groups):
    _, profiles, locate, lut = tiles.derive()
    blocks, order, mask = window(locate, profiles)
    sources.codes(profiles)
    sources.extend(profiles)
    anchors, reserved = reserve(profiles, locate, lut)
    check(not free(next(iter(lut))-anchors[0], anchors, reserved), "missed LUT overlap")
    report = dict(inputs=Counter(), selection=Counter(), groups=defaultdict(Counter))
    observations = defaultdict(lambda: defaultdict(list))
    for design in groups["training"]:
        image = b"".join(parse((Path("/images")/design).read_bytes(), design.split("/")[0]))
        local = {}
        for x, y, name, src in records(design, report["inputs"]):
            counts = report["groups"][category(name)]
            counts["total"] += 1
            if name in profiles:
                counts["original" if src in profiles[name] else "old_unseen"] += 1
                continue
            if (x, y) not in local:
                local[x,y] = extract(image, locate(f"x{x}y{y}z0")[0], blocks)
            observations[name][src].append((design, (x, y), local[x,y]))
    stats = report["selection"]
    stats["destinations"] = len(observations)
    pending = []
    for name, samples in sorted(observations.items()):
        for offset, values in candidates(samples, mask, order, stats):
            if free(offset, anchors, reserved):
                pending.append((name, offset, values))
            else:
                stats["reserved"] += 1
    if Path("/ownership.py").exists():
        import ownership
        pending, stats["unstable"] = ownership.stable_candidates(groups, pending, observations, locate)
    occupancy = Counter(b+d for _, d, _ in pending for b in anchors)
    extra = []
    for name, delta, values in pending:
        if any(occupancy[b+delta] != 1 for b in anchors):
            stats["overlap"] += 1
            continue
        extra.append((name, delta, values))
        for src, value in values:
            profiles[name].setdefault(src, {})[delta] = value
        stats["candidate_bits"] += 1
    for name, samples in observations.items():
        counts = report["groups"][category(name)]
        if name in profiles:
            counts["new_destinations"] += 1
            counts["new_sources"] += len(profiles[name])
        for src, rows in samples.items():
            counts["added" if src in profiles.get(name, {}) else "uncovered"] += len(rows)
    with Path("/model/inferred.json").open("x") as f:
        json.dump(extra, f)
    if Path("/idle.py").exists():
        import idle
        report["idle"] = idle.measure(groups, extra, observations, locate)
    return report


def predict(groups):
    _, profiles, locate, lut = tiles.derive()
    sources.codes(profiles)
    sources.extend(profiles)
    original = set(profiles)
    for name, offset, values in json.loads(Path("/profiles/inferred.json").read_bytes()):
        check(name not in original, "old owner")
        for key, value in values:
            profiles[name].setdefault(tuple(key), {})[offset] = value
    report = {}
    for group, designs in groups.items():
        counts = Counter()
        classes = defaultdict(Counter)
        report[group] = dict(counts=counts, groups=classes)
        for design in designs:
            query = []
            seen = set()
            for x, y, name, src in records(design, counts):
                row = classes[category(name)]
                row["total"] += 1
                if src not in profiles.get(name, {}):
                    row["unseen" if name in profiles else "no_field"] += 1
                    continue
                origin = "original" if name in original else "added"
                row[origin] += 1
                options = profiles[name]
                base = locate(f"x{x}y{y}z0")[0]
                positions = [base+p for p in sorted(options[src])]
                check(lut.isdisjoint(positions) and seen.isdisjoint(positions), "overlap")
                seen.update(positions)
                expected = [options[src][p-base] for p in positions]
                peers = [[v[p-base] for p in positions] for v in options.values()]
                other = next((v for v in peers if v != expected), None)
                query.append([name, origin, positions, expected, peers.count(expected), other])
            counts["bits"] += len(seen)
            with (Path("/predict")/(design.replace("/", "-")+".json")).open("x") as f:
                json.dump(query, f)
        check(counts["explicit"] == counts["destinations"]+counts["site"]+counts["outside_grid"]
              +counts["duplicates"], "coverage total")
    return report


def ownership(query):
    return {bit: (name, value) for name, _, positions, values, _, _ in query
            for bit, value in zip(positions, values, strict=True)}


def compare_owners(report, design, index, image, query):
    prior = Path("/previous")/(design.replace("/", "-")+".json")
    old = ownership(json.loads(prior.read_text()))
    new = ownership(query)
    original = json.loads((Path("/received")/f"{index}.json").read_text())
    check(len(old) == len(original), "different projection")
    counts = report.setdefault("comparison", Counter())
    for bit, value, measured in original:
        owner, expected = old[bit]
        check(expected == value and pins.at(image, bit) == measured, "changed image or expected value")
        if bit not in new:
            status = "removed"
        else:
            actual_owner, current = new[bit]
            status = "retained" if actual_owner == owner else "reassigned"
            if status == "retained":
                check(current == expected, "retrained old prediction")
            counts[status+"_wrong"] += current != measured
        counts[status] += 1
        counts[status+"_old_wrong"] += value != measured
    for bit in new.keys()-old.keys():
        counts["added"] += 1
        counts["added_wrong"] += pins.at(image, bit) != new[bit][1]


def verify(groups):
    import transport
    diagnostics = []
    template = transport.template((Path("/images")/groups["original"][0]).read_bytes())
    report = dict(groups={}, first={}, controls=[], total=Counter(bits=0, wrong=0), errors=Counter())
    index = 0
    for group, designs in groups.items():
        classes = report["groups"][group] = defaultdict(Counter)
        for design in designs:
            query = json.loads((Path("/predict")/(design.replace("/", "-")+".json")).read_bytes())
            raw = (Path("/images")/design).read_bytes()
            project = design.split("/")[0]
            image = parse(raw, project)
            top = "yadan_blink" if project == "hand_blink" else project
            if Path("/previous").exists() and group != "held":
                compare_owners(report, design, index, image, query)
            points = []
            for name, origin, pos, expected, matches, other in query:
                actual = [pins.at(image, p) for p in pos]
                points.extend(zip(pos, expected, actual, strict=True))
                errors = sum(a != b for a, b in zip(expected, actual, strict=True))
                stats = classes[category(name)]
                stats[origin+"_bits"] += len(actual)
                report["total"]["wrong"] += errors
                if errors:
                    stats[origin+"_failed"] += 1
                    report["errors"][name] += errors
                    report["first"].setdefault(group, dict(design=design, destination=name,
                                                           kind=origin, wrong_bits=errors))
                    for n, (a, b) in enumerate(zip(actual, expected, strict=True)):
                        if a != b:
                            diagnostics.append(dict(design=design, destination=name, bit=pos[n],
                                                    column=n, width=len(actual), actual=a, expected=b))
                    continue
                stats[origin+"_matches"] += 1
                if matches == 1:
                    stats[origin+"_unique"] += 1
                if not report["controls"] and origin == "added" and len(set(actual)) == 2:
                    swap = actual[:]
                    a, b = swap.index(0), swap.index(1)
                    swap[a], swap[b] = swap[b], swap[a]
                    report["controls"] = [
                        reject("field value", sources.same_code, actual, other),
                        reject("field value", sources.same_code, swap, expected)]
                    sources.same_code(actual, expected)
            report["total"]["bits"] += len(points)
            with (Path("/inspect")/f"{index}.json").open("x") as f:
                json.dump(points, f)
            with (Path("/inspect")/f"{index}.toml").open("x") as f:
                f.write(Path("/part").read_text()+"\n"+transport.envelope(raw, template, top))
            if project == "hand_blink" and not Path("/inspect/wrong-top.toml").exists():
                with Path("/inspect/wrong-top.toml").open("x") as f:
                    f.write(Path("/part").read_text()+"\n"+transport.envelope(raw, template, project))
            index += 1
    expected_count = 180 if "special" in groups else 156 if "held" in groups else 132 if "new" in groups else 108
    check(report["controls"] and index == expected_count, "counterexamples")
    with Path("/inspect/differences.json").open("x") as f:
        json.dump(diagnostics, f)
    return report


if __name__ == "__main__":
    names = json.loads(Path("/cases.json").read_bytes())
    if Path("/model").exists():
        result = train(names)
    elif Path("/images").exists():
        result = verify(names)
    else:
        result = predict(names)
    print(json.dumps(result, indent=2))
