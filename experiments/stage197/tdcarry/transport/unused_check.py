"""Independent observations of the main payload only; no startup commands are synthesized."""
import json
from pathlib import Path
import re
import sys
import tomllib

from audit import command_values, unpack
from frames import check, parse
from literal import declaration
from pins import at, changes
from projection import frames
from properties import pnl, receipt
from readback import reject

TEST = json.loads(Path("/cases.json").read_bytes())
PINS = dict(clk="34", key_n="50", led="23")
OWNER = "idle_pad_set"
LED = "led"


def occupied(path, wanted):
    pads = re.findall(r"^\s*LOCATION:P(\d+)$", pnl(path), re.M)
    check(sorted(pads) == sorted(wanted), "occupied pins")


def read(design, controls):
    original = Path("/"+design)
    used = ("34", "50", "54", "52") if design == "yadan_monitor" else PINS.values()
    occupied(original/"check.pnl", used)
    original_image = (original/"design.bit").read_bytes()
    parse(original_image, design)
    baseline = unpack(original_image.partition(b"\n\n")[2])
    images = {}
    for name in controls:
        root = original/name
        check(receipt(root, TEST["settings"][name], original/"check.pnl") == 0, "nonzero version")
        raw = (root/"td/design.bit").read_bytes()
        images[name] = parse(raw, design)
        values, matched, _ = command_values(raw)
        check(matched and values["C1"][0] == 0, "user code")
        blocks = unpack(raw.partition(b"\n\n")[2])
        check(blocks[:8] == baseline[:8] and blocks[9:13] == baseline[9:13]
              and blocks[-8:] == baseline[-8:], "another command changed")
        if name in ("pullup", "restore"):
            check(blocks == baseline, "did not restore full binary body")
    return images


def group(fields, policy, pin):
    # Re-assert an existing pad setting to bind the control group to a site.
    # The separate fixed-pad checks are mandatory: a trigger is not an AND.
    members = [dict(site=LED, **pin)]
    for axis in ("none", "keeper"):
        for bit in fields[axis]:
            members.append(dict(resource=OWNER, bit=bit, value=policy in (axis, "pulldown")))
    return dict(name="unused_"+policy, triggers=[LED], members=members)


def train(model):
    images = read("hand_blink", ("pullup", "none", "keeper"))
    fields = dict(pins=PINS)
    owned = {w["bit"] for s in model["sites"]+model["switches"] for w in s.get("writes", [])}
    owned.update(model["modes"]["ten"]["nodes"][0]["offsets"])
    check(len(owned) == 4163 and not model["ones"], "connected scope")
    selected = set()
    for axis in ("none", "keeper"):
        points = changes(images["pullup"], images[axis])
        check(len(points) == 63 and points.isdisjoint(owned | selected), "new positions")
        check(not any(at(images["pullup"], bit) for bit in points), "initial setting")
        fields[axis] = sorted(points)
        selected.update(points)
    with Path("/data/fields.json").open("x") as dst:
        print(json.dumps(fields), file=dst)
    check({s["name"]:s["pad"] for s in model["sites"] if "pad" in s} == PINS, "available pads")
    led, = [site for site in model["sites"] if site["name"] == LED]
    check(not model.get("groups") and OWNER not in model["resources"], "existing group")
    model["resources"].append(OWNER)
    model["requires"].append("groups")
    for name in ("pullup", "none", "keeper", "pulldown", "conflict"):
        policy = "pullup" if name == "conflict" else name
        model["groups"] = [group(fields, policy, led["writes"][0])]
        if name == "conflict":
            led["writes"].append(dict(bit=fields["none"][0], value=True))
        with Path("/data", name+".toml").open("x") as dst:
            dst.write(declaration(model))
    return dict(assigned=len(owned), explicit_zeroes=len(selected), overlap=len(owned & selected))


def match_levels(image, states):
    check(all(at(image, bit) == expected for bit, expected in states.items()), "wrong unused-pin setting")


def match_points(actual, expected):
    check(actual == expected, "unexpected unused-pin positions")


def occupied_transition(hand, serial, report):
    original = hand["pullup"]
    other = serial["pullup"]
    fresh, removed = {}, {}
    for option in ("none", "keeper", "pulldown"):
        first = changes(hand[option], original)
        second = changes(serial[option], other)
        check(not any(at(other, bit) for bit in second), "serial baseline")
        fresh[option], removed[option] = second-first, first-second
        report[option] = dict(positions=len(second), gained=len(fresh[option]), lost=len(removed[option]))
        count = 2 if option == "pulldown" else 1
        check(len(fresh[option]) == count and len(removed[option]) == 2*count, "changed pins")
    for diff in (fresh, removed):
        check(diff["none"] | diff["keeper"] == diff["pulldown"], "paired controls")
    base, pull = [parse(Path("/pad", name).read_bytes(), "yadan_blink") for name in ("base", "pull_led")]
    led = changes(base, pull)
    check(led == fresh["none"], "new positions do not match P23")
    bit, = led
    check(at(base, bit) == at(serial["none"], bit) and at(pull, bit) == at(other, bit), "P23 level")
    report["active_P23_matches_none"] = True
    return led


def audit(model):
    fields = json.loads(Path("/fields.json").read_bytes())
    hand, serial, divider = [read(design, TEST["settings"]) for design in
                             ("hand_blink", "yadan_monitor", "yadan_blink")]
    report = dict(revision=TEST["revision"], board="not_run", timing="not_verified",
                  serial={}, policies={}, divider={}, rejected=[], conflict="compiler rejected opposite write")
    active = occupied_transition(hand, serial, report["serial"])
    expected = set(fields["none"]+fields["keeper"])
    check(len(expected) == 126 and not active & expected and fields["pins"] == PINS, "active overlap")
    missing = {}
    base, old = None, None
    led, = [site for site in model["sites"] if site["name"] == LED]
    anchor = led["writes"][0]
    policies = dict.fromkeys(TEST["edits"], "pullup") | {k:k for k in ("none", "keeper", "pulldown")}
    for name, policy in policies.items():
        reference = name if name in TEST["edits"] else "base"
        td = parse(Path("/vendor", reference).read_bytes(), "yadan_blink") if name in TEST["edits"] else divider[policy]
        root = Path("/runs", name)
        actual = frames((root/"image.bit").read_bytes())
        info = json.loads((root/"report.json").read_bytes())
        check(info["implementation"] == "native" and info["image_bytes"] == 624470
              and info["timing"] == "not_verified" and info["board"] == "not_run", "delivery")
        check(info["pins"] == PINS, "board pin set")
        binding, = info["device_bindings"]["groups"]
        check(binding == group(fields, policy, anchor), "missing or wrong member")
        current = Path("/7", reference)
        for filename in ("circuit.json", "layout.json"):
            check((root/filename).read_bytes() == (current/filename).read_bytes(), "changed "+filename)
        layout = json.loads((root/"layout.json").read_bytes())
        sites = [model["sites"][index] for index in layout["sites"]]
        check({s["name"]:s["pad"] for s in sites if "pad" in s} == PINS, "pad occupancy")
        before = frames((current/"image.bit").read_bytes())
        delta = changes(actual, before)
        levels = {p:at(hand[policy], p) for p in expected}
        match_levels(actual, levels)
        match_levels(td, levels)
        match_points(delta, {pos for pos in expected if levels[pos]})
        missing_now = changes(td, actual)
        check(all(at(td, p) for p in missing_now), "extra writes")
        if name == "base":
            base = actual
            missing = missing_now
            check(len(missing) == 91 and not missing & (expected | active), "unknown ones")
        if policy == "pullup":
            earlier = frames(Path("/6", name, "image.bit").read_bytes())
            gap = changes(td, earlier)
            if old is None:
                old = gap
            check(gap == old and len(gap) == 100 and all(at(td, bit) for bit in gap)
                  and not gap & expected and missing < gap, "earlier differences")
            check(before == actual, "default payload")
            report["divider"][name] = dict(confirmed_zeroes=len(expected), missing=len(missing_now),
                                           stale_missing=len(gap), overlap=len(missing_now & expected))
        check(missing_now == missing, "different unresolved positions")
        if reference == "base":
            change = changes(actual, base)
            match_points(change, changes(divider[policy], divider["pullup"]))
            match_points(change, changes(hand[policy], hand["pullup"]))
            report["policies"][policy] = dict(changed=len(change), missing=len(missing_now))
    check(divider["restore"] == divider["pullup"], "divider restoration")
    faults = report["rejected"]
    faults.append(reject("unexpected unused-pin positions", match_points, expected-active, expected|active))
    faults.append(reject("unexpected unused-pin positions", match_points, expected-{min(expected)}, expected))
    faults.append(reject("wrong unused-pin setting", match_levels, base, {min(expected):1}))
    faults.append(reject("wrong unused-pin setting", match_levels, base, {p:at(hand["none"], p) for p in expected}))
    match_levels(base, {p:0 for p in expected})
    report["status"] = "ok"
    return report


if __name__ == "__main__":
    part = tomllib.loads(Path("/input.toml").read_text())
    print(json.dumps(train(part) if sys.argv[1] == "train" else audit(part), indent=2))
