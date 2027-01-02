"""Decode delta fields, then compare the physical plan and all primary frame changes."""
from pathlib import Path
import json

from fanout import flip
from frames import check, parse
from pads import load
from pins import at, changes
from projection import frames
from readback import reject
from selection import ALL, BOARDS, CONFIG, CONTROL, PORTS


def replay(selected, events):
    prior = held = None
    count = 0
    for event in events:
        inputs = event["inputs"]
        clk = inputs["clk"]
        edge = prior != clk and prior is not None and clk == int("fall" not in selected)
        if inputs["rst"] == int("negative_reset" not in selected) and (edge or "sync" not in selected):
            held = int("preset" in selected)
        elif edge and inputs["enable"] == int("negative_enable" not in selected):
            held = inputs["data"]
        if "expect" in event:
            check(event["expect"]["led"] == held, "register event")
            count += 1
        prior = clk
    check(count == 12, "event count")
    return count


def decode(image, fields, active):
    moved = set()
    for addr, previous in active.items():
        if at(image, addr) != previous:
            moved.add(addr)
    result = set()
    for name, rows in fields.items():
        if all(addr in moved for addr, _ in rows):
            result.add(name)
    claimed = {addr for name in result for addr, _ in fields[name]}
    check(moved == claimed and not {"drive4", "drive12"} <= result, "invalid field code")
    return result


def audit_register(root, receipt, observed, selected):
    pins = dict(PORTS, key_n="50") if root.name == "mixed" else PORTS
    check(receipt["pins"] == pins and receipt["switches"] == 0, "register boundary")
    cells = json.loads((root/"delivery/circuit.json").read_bytes())["cells"]
    nets = {c["name"]: c for c in cells}
    check(len(cells) == len(pins)+1 and nets["clk"]["kind"] == "clock", "one output register")
    ff = nets["held"]
    sync = "sync" in observed
    want = {"D": "data", "EN": "enable", "CLK": "clk", "SRST" if sync else "ARST": "rst"}
    check(ff["inputs"] == {k: nets[n]["outputs"]["O"] for k, n in want.items()} and
          ff["outputs"] == {"Q": nets["led"]["inputs"]["I"]}, "register data or control")
    prefix = "sdff" if sync else "adff"
    polarity = "low" if "negative_reset" in observed else "high"
    value = int("preset" in observed)
    ce = "low" if "negative_enable" in observed else "high"
    edge = "_falling" if "fall" in observed else ""
    check(ff["kind"] == f"{prefix}_{polarity}_{value}_ce_{ce}{edge}", "control signature")
    check(observed == set(selected), "control selector")
    if root.name == "mixed":
        return 0
    return replay(observed, list(map(json.loads, (root/"events.jsonl").read_text().splitlines())))


def legacy():
    root = Path("/prior")
    bindings = json.loads((root/"report.json").read_bytes())["device_bindings"]
    fields = {w["bit"] for s in bindings["sites"]+bindings["switches"] for w in s["writes"]}
    check(len(fields) == 936, "prior fields")
    return fields, frames((root/"image.bit").read_bytes())


def audit(report):
    fields = json.loads(Path("/fields.json").read_bytes())
    levels = {a: v for rows in fields.values() for a, v in rows}
    register = {a: v for k in CONTROL for a, v in fields[k]}
    old_addresses, old = legacy()
    check(len(levels) == 18 and len(register) == 5 and old_addresses.isdisjoint(levels), "independent fields")
    report.update(board="not_run", timing="not_verified", version=Path("/production/revision.txt").read_text().strip(),
                  cases={}, absolute=0, comparisons=0, checked_events=0, faults={})
    original = Path("/plan").read_text()
    vendor = parse(Path("/original.bit").read_bytes(), "yadan_blink")
    blank = [bytes(488)]*1259
    for name, selected in ALL.items():
        sample = report["cases"][name] = {}
        expected = load(Path("/joint", name), original, selected)
        root = Path("/production/native", name)
        raw = (root/"delivery/image.bit").read_bytes()
        receipt = json.loads((root/"delivery/report.json").read_bytes())
        check(receipt["implementation"] == "native" and receipt["board"] == "not_run" and
              receipt["timing"] == "not_verified", "boundary")
        image = frames(raw)
        active = register if name in CONFIG else levels
        observed = decode(image, fields, active)
        sample["changed"] = len(changes(expected, vendor))
        if name in BOARDS:
            check(set(selected) == observed, "electrical selection")
            for file in ("circuit.json", "layout.json"):
                check((Path("/prior")/file).read_bytes() == (root/"delivery"/file).read_bytes(),
                      "changed counter circuit or layout")
            if name == "default":
                original_lamp = raw
            if name == "restore":
                check(original_lamp == raw, "lamp restoration")
            points = old_addresses | set(active)
            source = old
        else:
            report["checked_events"] += audit_register(root, receipt, observed, selected)
            points = set(active)
            source = blank
        if name == "c00":
            first = raw
            package = receipt["data_sha256"]
            base = image
        if name in CONFIG:
            check(receipt["data_sha256"] == package, "register package")
        if name == "undo":
            check(first == raw, "control restoration")
        check(changes(image, source) == {a for a in active if at(expected, a)}, "outside observation")
        difference = changes(expected, vendor)
        check(difference == {a for k in selected for a, _ in fields[k]}, "unexpected combined field")
        if name == "mixed":
            check(len(difference) == 17, "mixed depth")
            default = frames(original_lamp)
            check({p for p in active if at(default, p) != at(image, p)} == difference, "mixed delta")
        elif name in BOARDS:
            check(changes(image, frames(original_lamp)) == difference, "divider delta")
        else:
            check(changes(image, base) == difference, "register delta")
        sample["absolute"] = len(points)
        sample["different"] = sum(at(expected, p) != at(image, p) for p in points)
        check(sample["different"] == 0, "absolute comparison")
        report["absolute"] += len(points)
        report["comparisons"] += 1

    check([report["cases"][name]["changed"] for name in BOARDS] == [0, 6, 6, 6, 12, 0], "drive combinations")
    faults = report["faults"]
    broken = bytearray(first)
    broken[8] ^= 1
    faults["bad_checksum"] = reject("CRC 0", frames, broken)
    wrong = frames(Path("/production/native/inverted/delivery/image.bit").read_bytes())
    check(decode(wrong, fields, register) == {"negative_enable"}, "reversed declaration")
    vector = list(map(json.loads, Path("/production/native/c00/events.jsonl").read_text().splitlines()))
    faults["wrong_declaration"] = reject("register event", replay, decode(wrong, fields, register), vector)
    for key in CONTROL:
        corrupt = flip(first, fields[key][0][0])
        check(decode(corrupt, fields, register) == {key}, "wrong control")
        faults[key] = reject("register event", replay, decode(corrupt, fields, register), vector)
    drive = fields["drive4"][0][0]
    faults["partial_drive"] = reject("invalid field code", decode, flip(original_lamp, drive), fields, levels)
    check(decode(frames(first), fields, register) == set(), "recovered control")
    check(decode(frames(original_lamp), fields, levels) == set(), "recovered board")
    replay(set(), vector)
    report["restored"] = True


if __name__ == "__main__":
    result = {}
    try:
        audit(result)
    finally:
        print(json.dumps(result, indent=2))
