"""Keep the placed pin order but make all sixteen comparison rows programmable."""
import json
from pathlib import Path
import sys
import tomllib

from frames import check, parse
from pins import at, changes
from projection import frames
from readback import reject

CASES = dict(base=3, zero=0, two=2, one=1, restore=3)
# Independently written expectations and physical equations in A..D order.
INTERVAL = [5_996_928, 5_997_952, 5_998_976, 6_000_000, 6_001_024]
EQUATIONS = ("~(A)*~(B)*~(C)*~(D)", "A*~(B)*~(C)*~(D)", "~(A)*B*~(C)*~(D)",
             "A*B*~(C)*~(D)", "~(A)*~(B)*C*~(D)")


def prepare():
    from model import physical_rows, toml
    rows, _ = physical_rows()
    table = tomllib.loads(Path("/before/device.toml").read_text())
    target, = [s for s in table["sites"] if s["mode"] == "ten"]
    offsets = rows("x3y2z1", "F0")
    check({w["bit"] for w in target.pop("writes")} == set(offsets), "replaced field")
    target["base"] = 0
    table["requires"].append("logic")
    table["revision"] = "terminal-1"
    for name, order in (("normal", offsets), ("reversed", offsets[::-1])):
        mode = dict(role="logic", inputs=list("abcd"), output="result", result="eq",
                    nodes=[dict(name="eq", op="table", address=list("abcd"), offsets=order)])
        table["modes"]["ten"] = mode
        with Path("/model", name+".toml").open("x") as dst:
            for key, item in table.items():
                print(key+"="+toml(item), file=dst)
    return dict(physical_rows=len(offsets), positions=len(table["sites"]))


def equation(text, key):
    original = "LUT0=("+EQUATIONS[3]+")"
    check(text.count(original) == 1, "comparator")
    return text.replace(original, "LUT0=("+EQUATIONS[key]+")")


def check_row(image, rows, key):
    from workloads import truth
    check(truth(image, rows) == 1 << key, "wrong comparison row")


def compare(output):
    import check as reference
    import feedback
    from predict import predictor
    from audit import read, full, locations

    locate = predictor(reference.pads(Path("/package/td.log").read_text(errors="replace")))
    fields = json.loads(Path("/fields.json").read_bytes())
    other, _, _ = feedback.read("hand", locate, fields)
    signature = [c.tables for c in feedback.chain(other)]
    text = Path("/original.pnl").read_text()
    rows = locate("x3y2z1")
    baseline = Path("/first/image.bit").read_bytes()
    before = frames(baseline)
    controls = json.loads(Path("/first/report.json").read_bytes())["device_bindings"]
    addresses = {w["bit"] for s in controls["sites"]+controls["switches"] for w in s["writes"]}
    check(len(addresses) == 936, "fixed window")
    output.update(absolute=len(addresses), cases={}, revision=Path("/native/revision.txt").read_text().strip(),
                  outside=json.loads(Path("/native/rejected.json").read_bytes()))
    for name, key in CASES.items():
        root = Path("/native", name, "delivery")
        pairs, raw, report = read(root)
        cell, _ = pairs["ten"]
        check(cell["kind"] == "lut" and len(cell["params"]) == 16, "live table")
        check(sum(c["kind"] == "lut" for c, _ in pairs.values()) == 1, "other programmable cell")
        layout = json.loads((root/"layout.json").read_bytes())
        if name == "base":
            identity, original = report["data_sha256"], layout
        check(identity == report["data_sha256"] and layout == original, "changed device or route")
        image = frames(raw)
        check_row(image, rows, key)
        diff = changes(image, before)
        check(diff == ({rows[3], rows[key]} if key != 3 else set()), "exact address delta")
        if key == 3:
            check(raw == baseline, "unchanged wire format")
        placed = equation(text, key)
        cells, info = feedback.project(placed, image, locate, fields)
        check(locations(cells.values()) <= addresses, "outside window")
        terminal = INTERVAL[key]-1
        full(pairs, feedback.chain(cells), 0, terminal)
        for lamp in (0, 1):
            check(not feedback.replay(cells, "count", "xumi$sys$release", signature, lamp, terminal),
                  "physical feedback")
        row = output["cases"][name] = dict(interval=terminal+1, row=key, changed=len(diff), mapping=report["mapping"],
                                            image_states=2*feedback.STATES, circuit_states=2*feedback.STATES,
                                            frames=info["frames"])
        if Path("/inputs").exists():
            for ext, content in (("pnl", placed.encode()), ("adc", Path("/adc").read_bytes())):
                with Path("/inputs", name+"."+ext).open("xb") as dst:
                    dst.write(content)
        else:
            vendor = Path("/vendor", name)
            check(json.loads((vendor/"sample.json").read_bytes())["steps"][0]["exit_code"] == 0 and
                  not any(tag in (vendor/"td.log").read_text(errors="replace").lower()
                          for tag in ("error:", "warning:")), "TD reload")
            received = (vendor/"td/check.pnl").read_text()
            check(received[received.index("Pnl Version:"):] == placed[placed.index("Pnl Version:"):],
                  "TD changed connections")
            actual = parse((vendor/"td/design.bit").read_bytes(), "yadan_blink")
            if name == "base":
                first = actual
            row["mismatches"] = sum(at(actual, p) != at(image, p) for p in addresses)
            check(not row["mismatches"] and changes(actual, first) == diff, "TD fields or delta")
    _, wrong, _ = read(Path("/native/reversed/delivery"))
    output["wrong_address"] = reject("wrong comparison row", check_row, frames(wrong), rows, 1)
    pairs, invalid, _ = read(Path("/native/unchecked/delivery"))
    cells, _ = feedback.project(equation(text, 4), frames(invalid), locate, fields)
    errors = feedback.replay(cells, "count", "xumi$sys$release", signature, 0, INTERVAL[4]-1)
    check(errors == {"count[12]": 6_001_023}, "fault not localized")
    output["missing_clear"] = errors
    output["rejected"] = reject("feedback next", full, pairs, feedback.chain(cells), 0, INTERVAL[4]-1)
    output["restored"] = True


if __name__ == "__main__":
    result = {}
    try:
        if sys.argv[1] == "prepare":
            result = prepare()
        else:
            compare(result)
    finally:
        print(json.dumps(result, indent=2))
