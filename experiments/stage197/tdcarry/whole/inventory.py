"""Account for every active request and classify only known sources of sharing."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import re

from frames import check, FRAMES, WIDTH
from prior import bitmap
from readback import reject
from scope import footprint
from trees import connect, endpoints, track


def alias(owners):
    check(len(set(owners)) == len(owners), "duplicate owner")
    if len(owners) == 1:
        return "direct"
    if set(owners) == {("site","led"),("group","unused_pullup")}:
        return "trigger"
    if set(owners) == {("site","clk"),("group","persistent_pins")}:
        return "trigger"
    if all(kind == "site" for kind,_ in owners):
        pair = [re.fullmatch(r"(x\d+y\d+z[0-3])q([01])_(clear|load|raw)", name) for _, name in owners]
        check(len(pair) == 2 and all(pair) and pair[0][1] == pair[1][1] and pair[0][2] != pair[1][2],
              "not one slice")
        return "paired"
    check(len({kind for kind,_ in owners}) == 1, "cross-net sharing")
    for tag,count in (("d",2), ("ce",3), ("clk",4)):
        if {name for _,name in owners} == {f"p23_{tag}_0_{n}" for n in range(count)}:
            return tag
    check(False, "not a shared route")


def inactive(graph, case, selected):
    text = Path("/"+case+".pnl").read_text()
    rows, terms, _ = endpoints(text, True)
    paths = connect(rows, terms)
    active = set()
    for pin, path in paths.items():
        rail = track(path)
        active.add("spine"+rail)
        if "slice[" in pin:
            active.add(pin.split("y")[0]+"spine"+rail)
    branches = {s["name"]:s for s in graph["switches"] if re.fullmatch(r"(x\d+)?spine[03]",s["name"])}
    check(len(branches) == 8 and active == selected & branches.keys(), "inactive branch")
    return {w["bit"] for name,s in branches.items() if name not in active for w in s["writes"]}


def count_writes(graph, root, case, written, actual, reference):
    layout = json.loads((root/"layout.json").read_bytes())
    table = json.loads((root/"report.json").read_bytes())["device_bindings"]
    edges = {(s["from"],s["index"]):s for s in table["switches"]}
    owners = defaultdict(list)
    selected = set()
    for net, path in layout["routes"].items():
        for hop in path:
            switch = edges[tuple(hop)]
            check(switch["name"] not in selected, "repeated switch")
            selected.add(switch["name"])
            for w in switch["writes"]:
                owners[w["bit"]].append(("net-"+net, switch["name"]))
    for index in layout["sites"]:
        site = table["sites"][index]
        for w in site["writes"]:
            owners[w["bit"]].append(("site", site["name"]))
        if site["name"] == "ten":
            for p in graph["modes"]["ten"]["nodes"][0]["offsets"]:
                owners[p].append(("lut","ten"))
    for group in table["groups"]:
        check(group["triggers"] == (["led"] if group["name"] == "unused_pullup" else ["clk"]), "group binding")
        for member in group["members"]:
            owners[member["bit"]].append(("group", group["name"]))
    expected = footprint(graph)
    unused = inactive(graph, case, selected)

    def valid(data):
        check(data.keys() == written.keys() == expected-unused, "missing or unowned request")
        shape = Counter(alias(v) for v in data.values())
        direct = shape.pop("direct")
        check(shape == dict(trigger=len(table["groups"]), paired=68, d=10, ce=12, clk=7), "unexpected sharing")
        total = sum(map(len,data.values()))
        check(total == len(data)+123+len(table["groups"]) and direct+97+len(table["groups"]) == len(data), "request census")
        return total, shape

    total, overlap = valid(owners)
    result = dict(requests=total, distinct_writes=len(written), repeated=total-len(written),
                  shared_positions=overlap, checked_inactive=len(unused), checked=len(expected))
    if case == "base":
        zero = next(p for p,level in written.items() if not level)
        other = next(p for p in range(FRAMES*WIDTH*8) if p not in expected)
        duplicate = next(v for v in owners.values() if v[0][0].startswith("net-"))
        result["rejected"] = [
            reject("missing or unowned request", valid, {p:v for p,v in owners.items() if p != zero}),
            reject("missing or unowned request", valid, owners | {other:[("site","unexpected")]}),
            reject("duplicate owner", alias, duplicate+duplicate[:1]),
            reject("not one slice", alias, [("site","x2y2z0q0_clear"),("site","x3y2z0q1_clear")]),
            reject("cross-net sharing", alias, [("net-1","p23_d_0_0"),("net-2","p23_d_0_1")]),
            reject("inactive branch", inactive, graph, case, selected-{"spine3"}),
        ]
        valid(owners)
    payload = int.from_bytes(b"".join(actual), "big")
    target = int.from_bytes(b"".join(reference), "big")
    unknown = FRAMES*WIDTH*8-len(expected)
    unknown_ones = (target & ~bitmap(expected)).bit_count()
    check(not (payload ^ target) & bitmap(expected) and not payload & ~target, "payload mismatch")
    check(not payload & bitmap(unused), "inactive settings")
    check((target & ~payload).bit_count() == unknown_ones, "payload accounting")
    actual_file = (root/"image.bit").read_bytes()
    td_file = Path("/"+case+".bit").read_bytes()
    result.update(unexplained_ones=unknown_ones, unexplained_zeroes=unknown-unknown_ones, unknown=unknown,
                  extra_high=(payload & ~target).bit_count(), payload_equal=actual == reference,
                  complete_file_equal=actual_file == td_file)
    return result
