"""Cross-check additional EG4 positions on the same design, without writing a bitstream."""
from itertools import combinations
import json
from pathlib import Path
import tomllib

from frames import FRAMES, WIDTH, check
from prior import bitmap, match_bindings, positions
from projection import frames
from readback import reject


def _payload(image):
    check(len(image) == FRAMES and all(len(row) == WIDTH for row in image), "frame geometry")
    return int.from_bytes(b"".join(image), "big")


def claim(groups):
    """Keep a sequence until group names and address disjointness have both been checked."""
    result = {}
    for name, settings in groups:
        check(name not in result, "duplicate group")
        check(settings and all(type(p) is int and v in (0, 1) for p,v in settings.items()), "bad setting")
        result[name] = settings
    for a,b in combinations(result.values(), 2):
        overlap = a.keys() & b.keys()
        check(all(a[p] == b[p] for p in overlap), "opposite claims")
        check(not overlap, "same-value claims")
    return result


def audit_expansion(before, after, td, previous, added, *, committed=None):
    """All three inputs are parsed main frames, never raw transfers.

    previous: independently checked set of addresses for the *same* edit.
    added: {group: {address: level}} from calibration, not the TD under test.
    committed: optional {address: level} of new physical writes from the
    selected declarations. Bytes alone cannot distinguish a skipped zero.
    """
    old, new, truth = map(_payload, (before, after, td))
    baseline = bitmap(previous)
    check(not old & ~baseline, "base contains unowned data")
    check(not (old ^ truth) & baseline, "base does not match target")
    check(not (old ^ new) & baseline, "old fields changed")
    claim(added.items())
    values = {p:v for group in added.values() for p,v in group.items()}
    check(previous.isdisjoint(values), "existing field reclaimed")
    if committed is not None:
        check(values == committed, "wrong or missing new write")
    extension = bitmap(values)
    ones = bitmap(p for p, value in values.items() if value)
    check((truth & extension) == ones, "wrong reference prediction")
    check((new & extension) == ones, "missing or wrong field")
    check(not new & ~(extension | baseline), "unassigned data added")
    remaining = truth ^ new
    check((truth ^ old).bit_count() == remaining.bit_count()+ones.bit_count(), "unexplained change")
    return dict(before=len(previous), added={k:len(v) for k,v in added.items()},
                added_ones=ones.bit_count(), covered=(baseline | extension).bit_count(),
                remaining_ones=remaining.bit_count(), writes_checked=committed is not None)


def footprint(graph):
    rows = graph["modes"]["ten"]["nodes"][0]["offsets"]
    check(not graph["ones"] and len(set(rows)) == len(rows) == 16, "initialization or row count")
    check({s["name"] for s in graph["sites"] if "base" in s} == {"ten"}, "unexpected table")
    members = {m["bit"] for group in graph.get("groups", ()) for m in group["members"]}
    return positions(graph["sites"] + graph["switches"]) | set(rows) | members


def load(path):
    return tomllib.loads(Path(path).read_text())


def active(graph, root, key):
    """Reconcile the declarations, chosen resources and actual payload, including low writes."""
    report = json.loads((root/"report.json").read_bytes())
    check(dict(revision=graph["revision"], status="ok", board="not_run", timing="not_verified",
               seed=1, implementation="native", image_bytes=624470).items() <= report.items(), "report")
    edges = match_bindings(graph, report["device_bindings"])
    layout = json.loads((root/"layout.json").read_bytes())
    cells = json.loads((root/"circuit.json").read_bytes())["cells"]
    values = {}
    switches = [edges[tuple(hop)] for path in layout["routes"].values() for hop in path]
    check(len(switches) == report["switches"], "switch count")
    check(not set(report["disabled_switches"]).intersection(s["name"] for s in switches), "blocked")
    for i,cell in zip(layout["sites"], cells, strict=True):
        site = graph["sites"][i]
        if site["name"] == "ten":
            check(site["base"] == 0 and cell["params"] == [int(j == key) for j in range(16)], "key")
            rows = graph["modes"]["ten"]["nodes"][0]["offsets"]
            values.update(zip(rows, cell["params"], strict=True))
        switches.append(site)
    groups = graph.get("groups", [])
    check(report["device_bindings"].get("groups", []) == groups, "compiled groups")
    if groups:
        selected = [graph["sites"][i] for i in layout["sites"]]
        pads = {s["name"]:s["pad"] for s in selected if "pad" in s}
        check(pads == report["pins"] == dict(clk="34", key_n="50", led="23"), "active pads")
        check([g["triggers"] for g in groups] in ([["led"]], [["led"],["clk"]]), "unused triggers")
        switches.extend(dict(writes=g["members"]) for g in groups)
    for owner in switches:
        for write in owner.get("writes", ()):
            p,v = write["bit"], write["value"]
            check(values.setdefault(p,v) == v, "opposed active settings")
    image = frames((root/"image.bit").read_bytes())
    check(bitmap(p for p,v in values.items() if v) == _payload(image), "active settings")
    return image, values


def additions(old, selected, previous, proposed):
    check(previous <= proposed, "lost previous field")
    check(old.items() <= selected.items(), "old active writes missing")
    check((selected.keys() & previous) == old.keys(), "old active scope changed")
    return {p:v for p,v in selected.items() if p not in previous}


def faults(before, after, td, previous, groups, actual):
    def explicit(**opts):
        return audit_expansion(before, after, td, previous,
                               opts.get("groups", groups), committed=opts.get("writes", actual))

    def flip(image, p):
        index, bit = divmod(p, WIDTH*8)
        result = list(image)
        row = bytearray(result[index])
        row[bit//8] ^= 128 >> (bit%8)
        result[index] = bytes(row)
        return result

    first = min(previous)
    zero = min(p for p,v in actual.items() if not v)
    one = min(p for p,v in actual.items() if v)
    missed = _payload(td) & ~_payload(after)
    check(missed, "no omitted one to inject")
    unowned = WIDTH * FRAMES * 8 - missed.bit_length()
    wrong = {name:dict(v) for name,v in groups.items()}
    next(g for g in wrong.values() if one in g)[one] = 0
    faults = [
        reject("duplicate group", claim, [("a", {zero:0}), ("a", {one:1})]),
        reject("same-value claims", claim, [("a", {zero:0}), ("b", {zero:0})]),
        reject("opposite claims", claim, [("a", {one:1}), ("b", {one:0})]),
        reject("existing field reclaimed", lambda: explicit(groups=groups | {"again":{first:0}})),
        reject("lost previous field", additions, {}, {}, previous, previous - {first}),
        reject("wrong or missing new write", lambda: explicit(writes={p:v for p,v in actual.items() if p != zero})),
        reject("wrong reference prediction", audit_expansion, before, after, td, previous, wrong),
        reject("old fields changed", audit_expansion, before, flip(after, first), td, previous, groups),
        reject("missing or wrong field", audit_expansion, before, flip(after, one), td, previous, groups),
        reject("unassigned data added", audit_expansion, before, flip(after, unowned), td, previous, groups),
        reject("frame geometry", audit_expansion, before, [after[0][:-1], *after[1:]], td, previous, groups),
    ]
    explicit()
    return faults
