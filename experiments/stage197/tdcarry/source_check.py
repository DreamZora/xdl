"""Match source selections to the actual absolute rows before reading the two lamps."""
import json
from pathlib import Path
import re
import sys

from frames import check
from pins import at, changes
from readback import payload

MASKS = (0, 1, 2, 3, 0)


def change(text, mask):
    for lane in range(2):
        field = f"REG{lane}_SD:MI"
        check(text.count(field) == 1, "register source")
        if (mask >> lane) & 1:
            text = text.replace(field, f"REG{lane}_SD:F")
    return text


def prepare(result):
    for tag, tile in (("training", "x1y56"), ("test", "x38y4")):
        written = 0
        for z in range(4):
            root = Path("/", tag, str(z))
            text = (root/"base.pnl").read_text()
            check(f"location {tile}_{z};" in text and text.count("DFFMODE:FF") == 1, "two registers")
            for n, mask in enumerate(MASKS):
                stem = Path("/inputs", tag, f"z{z}-{n}")
                with stem.with_suffix(".pnl").open("x") as out:
                    out.write(change(text, mask))
                with stem.with_suffix(".adc").open("xb") as out:
                    out.write((root/"base.adc").read_bytes())
                written += 1
        result[tag] = written


def collect(tag, z):
    base = None
    images = []
    for n, mask in enumerate(MASKS):
        root = Path("/selectors", tag, f"z{z}-{n}")
        check(json.loads((root/"sample.json").read_bytes())["steps"][0]["exit_code"] == 0, "TD exit")
        log = (root/"td.log").read_text(errors="replace").lower()
        check("error:" not in log and "warning:" not in log, "TD diagnostic")
        text = (root/"td/check.pnl").read_text()
        text = text[text.index("Pnl Version:"):]
        prior = Path("/selectors", "initial_"+tag, f"z{z}-{n}", "td")
        stable = (prior/"check.pnl").read_text()
        check(text == stable[stable.index("Pnl Version:"):], "reload placement")
        if base is None:
            base = text
            check("MODE:LOGIC" in text and text.count("DFFMODE:FF") == 1 and
                  all("element, mi["+str(i)+"]" in text for i in range(2)), "reloaded pins")
        check(text == change(base, mask), "TD rewired a register")
        data = payload((root/"td/design.bit").read_bytes())
        check(data == payload((prior/"design.bit").read_bytes()), "reload payload")
        images.append(data)
    return images


def calibrate(output, locate):
    table = {}
    occupied = set()
    for tag, tile in (("training", "x1y56"), ("test", "x38y4")):
        delta = locate(tile+"z0")[0]-locate("x1y56z0")[0]
        rows = output[tag] = []
        for z in range(4):
            images = collect(tag, z)
            diffs = [changes(image, images[0]) for image in images]
            summary = dict(z=z, changes=list(map(len, diffs)))
            rows.append(summary)
            if tag == "training":
                for i in range(2):
                    check(len(diffs[1+i]) == 1, "non-unit selector")
                    address, = diffs[i+1]
                    check(address not in occupied, "overlapping selectors")
                    occupied.add(address)
                    table[z, i] = address, at(images[0], address)
            points = [table[z, lane][0]+delta for lane in range(2)]
            for mask, data, diff in zip(MASKS, images, diffs, strict=True):
                expected = {point for lane, point in enumerate(points) if mask >> lane & 1}
                check(expected == diff, "unexplained changes")
                for lane, point in enumerate(points):
                    check(at(data, point) == table[z, lane][1] ^ (mask >> lane & 1), "absolute selection")
            summary.update(absolute=10, wrong=0, restored=images[-1] == images[0])
    return table


def selection(tile, z, lane, table, locate):
    at_origin, base = table[z, lane]
    return at_origin + locate(tile+"z0")[0]-locate("x1y56z0")[0], base


def attach(output, table, locate):
    import tomllib
    from source import toml
    part = tomllib.loads(Path("/part/device.toml").read_text())
    addresses = {w["bit"] for s in part["sites"]+part["switches"] for w in s["writes"]}
    check(len(addresses) == 936, "previous controls")
    drivers = {s["pins"]["result"] for s in part["sites"] if s["mode"].startswith("clear")
               and "result" in s["pins"]}
    # Low sum comes from the helper; the other adder outputs are MI inputs
    # unless a combinational gate intervenes between the segment and D.
    drivers.update(["d0", "lit_next"])
    check(len(drivers) == 12, "local table outputs")
    sources = {}
    for site in part["sites"]:
        key = re.fullmatch(r"(x\d+y\d+)z(\d)q(\d)_(load|clear|raw)", site["name"])
        if not key:
            continue
        addr, base = selection(key[1], int(key[2]), int(key[3]), table, locate)
        select = site["pins"]["data"] in drivers
        check(addr not in addresses and sources.setdefault(addr, select) == select, "field overlap")
        site["writes"].append(dict(bit=addr, value=bool(base ^ select)))
    check(len(sources) == 26 and sum(sources.values()) == 12, "input census")
    part["revision"] = "register-inputs-1"
    with Path("/model/device.toml").open("x") as dst:
        for k, value in part.items():
            print(k+"="+toml(value), file=dst)
    for name in ("base", "half", "column", "two", "all", "restore"):
        with Path("/model", name+".json").open("xb") as dst:
            dst.write(Path("/part", name+".json").read_bytes())
    output["model"] = dict(total=len(sources)+len(addresses), selectors=len(sources), local=sum(sources.values()))


def read(output, table, locate):
    from audit import read as delivery, full
    import feedback
    from fanout import flip
    from frames import parse
    from projection import frames
    from readback import reject

    def assignments(regs):
        values = {}
        for name, (cell, lane, source) in regs.items():
            x, y, z = cell.xyz
            p, base = selection(f"x{x}y{y}", z, lane, table, locate)
            values[name] = p, base ^ (source == "F")
        check(len(values) == len({p for p, _ in values.values()}) == 26, "source count")
        return values

    def match(data, values):
        check(all(at(data, p) == v for p, v in values.values()), "source mismatch")

    fields = json.loads(Path("/fields.json").read_bytes())
    hand, _, _ = feedback.read("hand", locate, fields)
    _, regs = feedback.states(hand, "phase", "released")
    match(parse(Path("/hand.bit").read_bytes(), "hand"), assignments(regs))
    root = Path("/selectors")
    original = root/"moves/base/td"
    vendor = parse((original/"design.bit").read_bytes(), "yadan_blink")
    placed, _ = feedback.project((original/"check.pnl").read_text(), vendor, locate, fields)
    chain = feedback.chain(placed)
    _, regs = feedback.states(placed, "count", "xumi$sys$release")
    values = assignments(regs)
    match(vendor, values)
    output.update(hand=26, target=26, cases={})
    for name, init in json.loads(Path("/cases.json").read_bytes()).items():
        pairs, raw, report = delivery(root/"production/divider"/name/"delivery")
        prior, old, _ = delivery(root/"first_delivery/divider"/name/"delivery")
        check(all(k in prior and c == prior[k][0] for k, (c, _) in pairs.items()), "changed layout")
        full(pairs, chain, init)
        image = frames(raw)
        match(image, values)
        check(changes(image, frames(old)) == {p for p, v in values.values() if v}, "unexpected change")
        bindings = report["device_bindings"]
        written = {w["bit"] for s in bindings["sites"]+bindings["switches"] for w in s["writes"]}
        check(len(written) == 962, "written positions")
        for net, (addr, value) in values.items():
            cell = net if net != feedback.LAMP else "lit"
            site, = [s for c, s in pairs.values() if c["name"] == cell]
            check(dict(bit=addr, value=bool(value)) in site["writes"], "missing selector")
        folder = "edits" if name in ("low", "both", "high", "undo") else "moves"
        target = parse((root/folder/name/"td/design.bit").read_bytes(), "yadan_blink")
        check(all(at(image, p) == at(target, p) for p in written), "absolute projection")
        if name == "base":
            first, original_bytes = image, raw
            p, _ = values["count[0]"]
            output["faults"] = [reject("source mismatch", match, flip(raw, p), values)]
            for other in ("count[6]", "count[1]"):
                damaged = dict(values)
                a, v = values["count[0]"]
                b, w = values[other]
                check(v != w, "insensitive swap")
                damaged["count[0]"], damaged[other] = (b, v), (a, w)
                output["faults"].append(reject("source mismatch", match, image, damaged))
            output["faults"].append(reject("source count", assignments, dict(list(regs.items())[1:])))
        check(changes(image, first) == changes(target, vendor), "full delta")
        if name in ("restore", "undo"):
            check(raw == original_bytes, "restoration")
        output["cases"][name] = dict(absolute=len(written), wrong=0, changed=len(changes(image, first)))


if __name__ == "__main__":
    report = {}
    try:
        if sys.argv[1] in ("inputs", "repeat"):
            prepare(report)
        else:
            import check as reference
            from predict import predictor
            locate = predictor(reference.pads(Path("/package/td.log").read_text(errors="replace")))
            fields = calibrate(report, locate)
            (attach if sys.argv[1] == "model" else read)(report, fields, locate)
    finally:
        print(json.dumps(report, indent=2))
