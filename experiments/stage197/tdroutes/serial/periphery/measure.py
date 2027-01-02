"""Separate active-clock trunk, package options and intentional zeroes across user designs."""
import json
from pathlib import Path
import re
import sys
import tomllib

from audit import command_values
from frames import check, parse
from pins import at, changes
from projection import frames
from properties import receipt
from readback import payload, reject
from sequences import ARCS, CORE, LEFT, RIGHT, alter, cuts
from trees import connect, endpoints, track

DEST = CORE.replace(".", "_")
PINS = {"34", "50", "52", "54"}


def read(name):
    return json.loads(Path("/"+name+".json").read_bytes())


def save(name, data):
    with Path("/out", name+".json").open("x") as stream:
        print(json.dumps(data), file=stream)


def verify_layout(text, hand=False):
    occupied = re.findall(r"^\s*LOCATION:P(\d+)$", text, re.M)
    expected = {"34", "50", "23"} if hand else PINS
    check(len(occupied) == len(expected) and set(occupied) == expected, "unexpected board assignment")
    rows, terminals, _ = endpoints(text, True)
    paths = connect(rows, terminals)
    check(all(CORE in path for path in paths.values()), "users on another trunk")
    required = set(ARCS.values()) if hand else {ARCS["in"], ARCS["right"]}
    check({a+","+b for a,b in rows if CORE in (a,b)} == required, "wiring at fork")
    for key in ("DONE", "INIT"):
        check(text.count(key+"_PERSISTN:ENABLE\n") == 1, "device settings")
    return len(paths)


def control(root, text, command, hand=False):
    current = receipt(root, command, text)
    raw = (root/"td/design.bit").read_bytes()
    data = parse(raw, "hand_blink" if hand else "yadan_monitor")
    registers, matches, _ = command_values(raw)
    check(matches and registers["C1"][0] == current == 0, "version")
    return data, registers


def layouts(label, stats):
    hand = label == "hand"
    start = Path("/"+label+".pnl").read_text()
    adc = Path("/"+label+".adc").read_bytes()
    original = Path("/"+label+".bit").read_bytes()
    initial = parse(original, "hand_blink" if hand else "yadan_monitor")
    options = read("options")
    known = command_values(original)[0]
    deltas = {}
    stats["users"] = verify_layout(start, hand)
    stats["changes"] = counts = {}
    for name, lines in cuts(label):
        path = Path("/"+label)
        plan = path/"inputs"/(name+".pnl")
        check(plan.read_text() == alter(start, name, lines), "control plan")
        check((path/"inputs"/(name+".adc")).read_bytes() == adc, "changed ADC")
        command = options.get(name, "") if label == "other" else ""
        data, registers = control(path/name, plan, command, hand)
        check(all(registers[key] == known[key] for key in known if key != "C1"), "additional command")
        difference = changes(data, initial)
        if name in ("base", "restore", "pullup"):
            check(not difference and registers == known, "restoration")
        elif name not in options:
            check(all(at(initial,p) == 1 for p in difference), "not all cleared")
        else:
            check(all(at(initial,p) == 0 for p in difference), "not all set")
        deltas[name] = difference
        counts[name] = len(difference)
    return deltas


def fork(rows, hand):
    entering, right = rows["feed"], rows["right"]
    check(len(entering) == 2 and len(right) == 1 and not entering & right, "individual edges")
    normal = entering | right
    if hand:
        left = rows["left"]
        check(len(left) == 1 and not left & normal and rows["pair"] == normal and
              rows["pair_l"] == left|entering and rows["both"] == left|right, "premature shutdown")
        normal |= left
        all_off = rows["all"]
    else:
        all_off = rows["pair"]
    check(normal < all_off and len(all_off-normal) == 2, "incomplete shutdown")
    return all_off-normal


def verify_usage(images, active):
    for sample, image in enumerate(images):
        check(all(at(image, bit) == int(sample in (1, 2, 3)) for bit in active), "trunk lifetime")


def two_users(key):
    tile = key.split("-")[0]
    images = []
    for sample in range(5):
        root = Path("/"+key, str(sample))
        rows, terminals, _ = endpoints((root/"check.pnl").read_text(), True)
        branches = connect(rows, terminals)
        check(set(branches) == {tile+f".slice[{z}].clk" for z in (1, 2)}, "unexpected receivers")
        for index in range(2):
            route = branches[tile+f".slice[{index+1}].clk"]
            enabled = sample >> index & 1
            check(track(route) == str(3*enabled), "selected track")
            if enabled:
                check(CORE in route and (LEFT if key == "x3y2-12" else RIGHT) in route, "clock direction")
        images.append(payload((root/"design.bit").read_bytes()))
    check(images[0] == images[4], "pair restoration")
    first, second, both = [changes(row, images[0]) for row in images[1:4]]
    shared = first & second
    check(len(shared) == 6 and shared <= both, "receiver intersection")
    verify_usage(images, shared)
    return images, shared


def idle(expected):
    primary = Path("/serial.pnl")
    root = Path("/idle")
    variants = {}
    for name, command in read("options").items():
        variants[name] = control(root/name, primary, command)[0]
    base = variants["pullup"]
    check(base == variants["restore"], "pad restoration")
    fields = {k:changes(v, base) for k,v in variants.items()}
    none, keeper = fields["none"], fields["keeper"]
    check(len(none) == len(keeper) == 62 and not none & keeper, "independent idle fields")
    check(fields["pulldown"] == none|keeper and all(not at(base, p) for p in none|keeper), "inactive levels")
    check(all(fields[name] == expected[name] for name in ("pullup", "none", "keeper", "pulldown")),
          "controls changed by placement")
    lamp = read("lamp")
    wrong = set(lamp["none"]+lamp["keeper"])
    check(len(wrong-fields["pulldown"]) == 4 and len(fields["pulldown"]-wrong) == 2, "lamp mismatch")
    return none, keeper


def train(report):
    rows = {}
    for label in ("hand", "serial", "other"):
        report[label] = {}
        rows[label] = layouts(label, report[label])
    trunk = fork(rows["hand"], True)
    for label in ("serial", "other"):
        check(fork(rows[label], False) == trunk, "layout-specific trunk")
        check(all(rows[label][n] == rows["hand"][n] for n in ("feed", "right")), "layout-specific selector")
    left, a = two_users("x3y2-12")
    right, b = two_users("x19y30-12")
    check(a & b == trunk|rows["hand"]["feed"], "unexplained clock positions")
    report["clock"] = dict(left_right_shared=len(a&b), feed=len(rows["hand"]["feed"]), active=len(trunk))
    setting = read("config")["config"]
    check(all(value for _,value in setting) and len(setting) == 2, "trained persistence controls")
    check(all(rows["other"][key] == {bit} for key,(bit,_) in zip(("done","init"), setting, strict=True)),
          "wrong configuration field")
    check(rows["other"]["joint"] == set(dict(setting)), "combined settings")
    none, keeper = idle(rows["other"])
    check(len(none|keeper|trunk|set(dict(setting))) == 128, "field overlap")
    report["idle"] = dict(none=len(none), keeper=len(keeper), pulldown=len(none|keeper))
    report["rejected"] = [reject("trunk lifetime", verify_usage, left, a|b),
                          reject("trunk lifetime", verify_usage, right, a|b)]
    save("extra", dict(device=setting, clock={DEST:[[p,1] for p in sorted(trunk)]},
                       unused=[[p,0] for p in sorted(none|keeper)]))
    save("controls", dict(none=sorted(none), keeper=sorted(keeper)))


def same_scope(actual, expected):
    check(actual == expected, "field mismatch")


def audit(report):
    original = frames(Path("/base.bit").read_bytes())
    vendor = parse(Path("/design.bit").read_bytes(), "yadan_monitor")
    report["revision"] = Path("/revision.txt").read_text().strip()
    check(verify_layout(Path("/design.pnl").read_text()) == 47, "wrong clock fanout")
    model = tomllib.loads(Path("/device.toml").read_text())
    active = {w["bit"]:w["value"] for row in model["sites"]+model["switches"] for w in row.get("writes", [])}
    extra = read("extra")
    trunk = dict(extra["clock"][DEST])
    static = dict(extra["device"])
    idle = dict(extra["unused"])
    all_fields = trunk|static|idle
    check(len(active) == 12707 and len(all_fields) == 128 and not active.keys() & all_fields.keys(), "coverage")
    check(all(at(vendor,p) == v == at(original,p) for p,v in active.items()), "previous fields")
    check(all(at(vendor,p) == v for p,v in all_fields.items()), "peripheral value")
    labels = read("labels")
    for kind, expected in (("persistent", static), ("constant_in_history", trunk)):
        actual = {row["position"] for row in labels if row["category"] == kind and row["history_hits"] == 233}
        same_scope(actual, set(expected))
    missing = changes(vendor, original)
    explained = set(trunk)|set(static)
    check(len(missing) == 39 and all(at(vendor,p) for p in missing) and explained <= missing,
          "not a subset of missing ones")
    controls = read("controls")
    report.update(board="not_run", timing="not_verified", fields=len(active), extra=len(all_fields),
                  newly_attributed=len(explained), remaining=len(missing-explained))
    report["rejected"] = [reject("field mismatch", same_scope, set(idle)-{min(idle)}, set(idle)),
                          reject("field mismatch", same_scope, set(controls["none"]), set(idle)),
                          reject("field mismatch", same_scope, set(static), set(trunk))]
    same_scope(set(controls["none"]+controls["keeper"]), set(idle))


if __name__ == "__main__":
    result = {}
    try:
        {"train":train, "audit":audit}[sys.argv[1]](result)
        result["status"] = "ok"
    finally:
        print(json.dumps(result, indent=2))
