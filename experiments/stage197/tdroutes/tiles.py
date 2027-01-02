"""Relocate observed switch choices using explicit PNL endpoints, not branch order."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import re

import pins
from frames import check, parse
from readback import reject


def split(name):
    tile, label = name.split("_", 1)
    x, y = map(int, re.fullmatch(r"x(\d+)y(\d+)", tile).groups())
    return x, y, label


def tile(x, y):
    return 1 <= x <= 39 and x % 8 != 0 and 1 <= y <= 70


def derive(*, samples=None):
    from audit import TRAIN, sample
    import predict
    import selection

    _, logic, _, pads, fabric = pins.controls()
    train = {order: sample("/train", order, pads, fabric) for order in TRAIN}
    _, _, expanded, fields = selection.derive(train, pads, fabric, logic)
    check(len(fields) == 68 and all(len(v) == 1 for v in fields.values()), "selector identity")
    aliases = {}
    for case in expanded.values():
        for pin in "abcd":
            route = case.routes[pin]
            for (_, src), (local, dst) in zip(route, route[1:-1]):
                check(aliases.setdefault((src, dst), local) == local, "multiple exit spellings")
            if samples is not None:
                for (exit_name, dst) in route[1:-1]:
                    x, y, name = split(dst)
                    sx, sy, label = split(exit_name)
                    if tile(x, y):
                        samples.append((x, y, name, (sx-x, sy-y, label), case.data))
    locate = predict.predictor(pads)
    origin = locate("x1y56z0")[0]
    selectors = defaultdict(dict)
    counts = Counter()
    for bit, candidates in fields.items():
        (dst, levels), = candidates.items()
        x, y, name = split(dst)
        if not tile(x, y):
            counts["edge_excluded"] += 1
            continue
        check((x, y) in {(1, 56), (1, 57)}, "unexpected calibration tile")
        offset = bit - locate(f"x{x}y{y}z0")[0]
        counts["local_bits"] += 1
        for src, value in levels.items():
            if src is None:
                continue
            sx, sy, label = split(aliases[src, dst])
            key = (sx-x, sy-y, label)
            values = selectors[name].setdefault(key, {})
            check(values.setdefault(offset, value) == value, "ambiguous local field")
    rows = json.loads(Path("/fields.json").read_text())
    local = set(locate("x1y56z0")+locate("x1y56z1"))
    for positions in rows.values():
        local.update(positions)
    check(len(local) == 192, "table footprint")
    lut = {p + locate(f"x{x}y{y}z0")[0] - origin
           for x in range(1, 40) for y in range(1, 71) if tile(x, y) for p in local}
    check(len(lut) == 470400, "grid footprint")
    counts["selectors"] = len(selectors)
    counts["observed_drivers"] = sum(map(len, selectors.values()))
    return counts, selectors, locate, lut


def unique(sources):
    check(len(set(sources)) == 1, "two sources")
    return sources[0]


def endpoints(text, selectors, stats):
    incoming = defaultdict(list)
    for raw_src, raw_dst in re.findall(r"^\s+(x\d+y\d+\.[^,\s]+),(x\d+y\d+\.[^;\s]+);$", text, re.M):
        x, y, name = split(raw_dst.replace(".", "_", 1))
        if name not in selectors:
            continue
        if not tile(x, y):
            stats["outside_grid"] += 1
            continue
        sx, sy, label = split(raw_src.replace(".", "_", 1))
        incoming[x, y, name].append((sx-x, sy-y, label))
    for (x, y, name), sources in sorted(incoming.items()):
        if len(set(sources)) != 1:
            stats["multiple_drivers"] += 1
            continue
        stats["duplicates"] += len(sources)-1
        src = unique(sources)
        yield x, y, name, src


def predict_case(text, selectors, locate, lut, stats):
    result = {}
    for x, y, name, src in endpoints(text, selectors, stats):
        values = selectors[name].get(src)
        if values is None:
            stats["unknown_source"] += 1
            continue
        stats["matches"] += 1
        at = f"x{x}y{y}z0"
        base = locate(at)[0]
        old = locate(at, former=True)[0]
        for offset, level in sorted(values.items()):
            pos = base+offset
            check(0 <= pos < 1259*3904 and pos not in lut, "table overlap or outside grid")
            check(pos not in result, "shared selector address")
            result[pos] = (level, name, old+offset)
    return result


def prepare(groups):
    counts, selectors, locate, lut = derive()
    report = dict(scope=counts, groups={})
    for group, names in groups.items():
        stats = report["groups"][group] = Counter()
        for i, name in enumerate(names):
            text = (Path("/plans")/name).read_text()
            points = predict_case(text, selectors, locate, lut, stats)
            with (Path("/predict")/f"{group}-{i}.json").open("x") as f:
                json.dump(sorted(points.items()), f)
            stats["designs"] += 1
            stats["bits"] += len(points)
            stats["no_queries"] += int(not points)
    return report


def verify(groups):
    import transport

    def require_bit(value, predicted):
        check(value == predicted, "wrong field")

    template = transport.template((Path("/images")/groups["initial"][0]).read_bytes())
    report = dict(groups={}, first={}, by_destination={}, controls=[])
    totals = defaultdict(Counter)
    for group, names in groups.items():
        stats = report["groups"][group] = Counter(bits=0, wrong=0)
        for i, name in enumerate(names):
            points = json.loads((Path("/predict")/f"{group}-{i}.json").read_text())
            raw = (Path("/images")/name).read_bytes()
            design = name.split("/")[0]
            image = parse(raw, design)
            query = []
            for bit, (value, destination, old) in points:
                actual = pins.at(image, bit)
                query.append([bit, value, actual])
                stats["bits"] += 1
                totals[destination]["bits"] += 1
                if bit != old:
                    stats["crossing"] += 1
                    stats["old_wrong"] += int(pins.at(image, old) != value)
                if actual != value:
                    stats["wrong"] += 1
                    totals[destination]["wrong"] += 1
                    report["first"].setdefault(group, dict(design=name, destination=destination,
                                                           index=len(query)-1, expected=value, actual=actual))
                elif not report["controls"]:
                    report["controls"] = [reject("wrong field", require_bit, 1-actual, value),
                                          reject("two sources", unique, ["a", "b"])]
                    require_bit(actual, value)
                    check(unique(["a"]) == "a", "restore")
            stats["designs"] += 1
            if group == "serial":
                root = Path("/inspect")
                with (root/f"{i}.json").open("x") as f:
                    json.dump(query, f)
                with (root/f"{i}.toml").open("x") as f:
                    f.write(Path("/part").read_text()+"\n"+transport.envelope(raw, template, design))
    report["by_destination"] = dict(sorted(totals.items()))
    return report


if __name__ == "__main__":
    cases = json.loads(Path("/cases.json").read_text())
    result = verify(cases) if Path("/images").exists() else prepare(cases)
    print(json.dumps(result, indent=2))
