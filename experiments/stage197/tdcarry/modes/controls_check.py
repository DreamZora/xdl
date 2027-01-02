"""Measure single edits, then make predictions on other placements without refitting."""
from pathlib import Path
import json
import re

from frames import check, parse
from pins import at, changes
from readback import payload
from variants import ALT, BASIC, COMBINED, HAND, REMOTE, RIPPLE, SINGLES, body, changed, remove_links


def sample(group, label, expected):
    where = Path("/td", group, label, label)
    check(json.loads((where/"sample.json").read_bytes())["steps"][0]["exit_code"] == 0, "TD status")
    log = (where/"td.log").read_text(errors="replace")
    check("Build number = 6.2.3.218141" in log and
          'start command "read_pnl ./original.pnl"' in log and
          'start command "read_adc ./original.adc"' in log and
          'start command "route' not in log, "TD flow")
    check(not re.search("error:|warning:", log, re.I), "TD diagnostic")
    request = Path("/plan", group, label, label+".pnl").read_text()
    check(request == expected, "wrong request")
    recorded = body((where/"td/check.pnl").read_text())
    if group == "breaks":
        # Removing a net can renumber the rest; no other field may change.
        expected, recorded = [re.sub(r"phyID=\d+", "phyID", x) for x in (expected, recorded)]
    check(recorded == expected, "placement or property drift")
    raw = (where/"td/design.bit").read_bytes()
    return parse(raw, "hand_blink") if group in ("chain", "breaks") else payload(raw)


def control(group, z, options):
    tile = "x1y56" if group == "train" else "x38y4"
    name = "z"+z+"_"
    plan = Path("/plan", group, name+"base", name+"base.pnl").read_text()
    check("location x15y1_0;" in plan and plan.count("model lslice;") == 1, "probe identity")
    for lane in (0, 1):
        for kind in "FG":
            check(f"INIT_LUT{kind}{lane}=16'B0000000000000000" in plan, "control truth")
    images = {tag:sample(group, name+tag, changed(plan, tile, z, BASIC, edit))
              for tag, edit in options.items()}
    check(images["base"] == payload(Path("/old", z+".bit").read_bytes()), "base frames changed")
    return images


def values(book, origin, selection):
    actual = {}
    for key, value in selection.items():
        for offset, level in book[key][value]:
            check(actual.setdefault(origin+offset, level) == level, "selector contention")
    return actual


def compare(before, after, previous, requested):
    check(previous.keys() == requested.keys(), "selector scope")
    expected = {k for k in previous if previous[k] != requested[k]}
    diff = changes(after, before)
    return dict(changed=len(diff), missed=len(expected-diff), extra=len(diff-expected),
                absolute=len(requested), wrong=sum(at(after, p) != level for p, level in requested.items()))


def correct(stats):
    return not any(stats[k] for k in ("missed", "extra", "wrong"))


def train(summary, locate):
    origin = locate("x1y56z0")[0]
    occupied = set()
    fields = json.loads(Path("/fields.json").read_bytes())
    tables = {p for field in fields.values() for p in field}
    for i in range(2):
        tables.update(locate("x1y56z"+str(i)))
    check(len(tables) == 192, "truth field count")
    book = {}
    for z in ("2", "3"):
        images = control("train", z, {"base":{}} | SINGLES | COMBINED)
        base = images["base"]
        row = summary[z] = dict(single={}, widths={}, combinations={})
        # Only the unedited case and single-attribute controls are used to
        # locate the affected bits. The second option may alter a different bit.
        modes = book[z] = {}
        for key, variants in ALT.items():
            distinct = {BASIC[key]:base}
            addresses = set()
            for value in variants:
                tag = key+"_"+value
                changed_bits = changes(images[tag], base)
                row["single"][tag] = len(changed_bits)
                addresses.update(changed_bits)
                distinct[value] = images[tag]
            check(addresses.isdisjoint(tables), "selection changed a truth row")
            check(addresses.isdisjoint(occupied), "shared selector requires a joint model")
            occupied.update(addresses)
            row["widths"][key] = len(addresses)
            modes[key] = {v:[[p-origin, at(data, p)] for p in sorted(addresses)]
                          for v, data in distinct.items()}
        before = values(modes, origin, BASIC)
        for label, edits in COMBINED.items():
            row["combinations"][label] = compare(base, images[label], before, values(modes, origin, BASIC | edits))
        row["restored"] = images["restore"] == base
    summary["bits"] = len(occupied)
    summary["valid"] = all(summary[z]["restored"] and
                           all(correct(item) for item in summary[z]["combinations"].values()) for z in book)
    with Path("/out/controls.json").open("x") as dst:
        json.dump(book, dst)
    check(summary["valid"], "joint edits differ from single controls")


def verify(summary, locate, book):
    remote = summary["remote"] = {}
    origin = locate("x38y4z0")[0]
    for z, modes in book.items():
        images = control("remote", z, REMOTE)
        first = images["base"]
        before = values(modes, origin, BASIC)
        remote[z] = {label:compare(first, images[label], before, values(modes, origin, BASIC | edits))
                     for label, edits in REMOTE.items()}
        check(first == images["restore"], "remote restore")

    source = Path("/plan/chain/base/base.pnl").read_text()
    baseline = parse(Path("/old/chain.bit").read_bytes(), "hand_blink")
    origin = locate("x2y2z0")[0]
    chain = summary["chain"] = {}
    for name, edits in HAND.items():
        expected = source
        before = {}
        new = {}
        for z in (2, 3):
            patch = edits.get(z, {})
            expected = changed(expected, "x2y2", z, RIPPLE, patch)
            before.update(values(book[str(z)], origin, RIPPLE))
            new.update(values(book[str(z)], origin, RIPPLE | patch))
        image = sample("chain", name, expected)
        chain[name] = compare(baseline, image, before, new)
        if name in ("base", "restore"):
            check(image == baseline, "chain restore")

    differences = summary["dedicated_links"] = {}
    for name, positions in [(f"cut{i}", [i]) for i in range(5)] + [("none", range(5))]:
        test = sample("breaks", name, remove_links(source, positions))
        differences[name] = len(changes(test, baseline))
    summary["valid"] = (all(correct(s) for z in remote.values() for s in z.values()) and
                        all(correct(s) for s in chain.values()))
    check(summary["valid"], "unexplained selector changes")
