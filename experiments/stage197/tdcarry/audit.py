"""Check actual mapped wires and bytes, using an independent placed-plan reader."""
from copy import deepcopy
import json
from pathlib import Path

import check as reference
import feedback
from fanout import flip
from frames import check, parse
from pins import at, changes
from predict import predictor
from projection import frames
from readback import reject


def read(root):
    cells = json.loads((root/"circuit.json").read_bytes())["cells"]
    placement = json.loads((root/"layout.json").read_bytes())["sites"]
    report = json.loads((root/"report.json").read_bytes())
    check(report["implementation"] == "native" and report["board"] == "not_run"
          and report["timing"] == "not_verified", "delivery boundary")
    sites = report["device_bindings"]["sites"]
    pairs = {sites[s]["name"]: (c, sites[s]) for c, s in zip(cells, placement, strict=True)}
    check(len(pairs) == len(cells), "overlapping placements")
    return pairs, (root/"image.bit").read_bytes(), report


def add(pairs, signals, chain):
    carry = None
    offset = 0
    for pos, source in enumerate(chain):
        cell, site = pairs[f"segment{pos}"]
        check([site["x"], site["y"]] == list(source.xyz[:2]), "segment placement")
        width = 4 if pos else 3
        entry = "in" if pos else "1"
        exit_role = "out" if pos != 5 else "sum"
        check(cell["kind"] == f"adder:{width}:a:{entry}:{exit_role}", "wrong segment")
        inputs, outputs = cell["inputs"], cell["outputs"]
        check(inputs.get("CI") == carry and (pos != 5) == ("QCO" in outputs), "carry endpoint")
        group = [signals[inputs[f"A{i}"]] for i in range(width)]
        check(group == feedback.INPUT[offset:offset+width], "input order")
        ci = signals[carry] if carry is not None else feedback.MASK
        for i, value in enumerate(group):
            signals[outputs[f"Q{i}"]] = value ^ ci
            ci &= value
        carry = outputs.get("QCO")
        if carry is not None:
            signals[carry] = ci
        offset += width
    check(offset == feedback.BITS and carry is None, "chain extent")


def full(pairs, chain, init, terminal=feedback.TERMINAL):
    cells = {cell["name"]: cell for cell, _ in pairs.values()}
    clock = cells["clk"]["outputs"]["O"]
    reset = cells["key_n"]["outputs"]["O"]
    first, second = (cells[f"xumi$sys$release[{i}]"] for i in range(2))
    ground = pairs["gnd"][0]
    check(ground["kind"] == "truth:0", "ground")
    for stage, d in ((first, ground["outputs"]["O"]), (second, first["outputs"]["Q"])):
        check(stage["kind"] == "adff_low_1" and stage["inputs"] == dict(CLK=clock, D=d, ARST=reset),
              "raw assertion")
    release = second["outputs"]["Q"]
    regs = [cells[f"count[{i}]"] for i in range(23)]
    for i, reg in enumerate(regs):
        check(reg["kind"] == f"adff_high_{(init >> i) & 1}" and
              reg["outputs"]["Q"] == cells[f"q[{i}]"]["inputs"]["I"], "count identity")
    lit, pad = cells["lit"], cells["pad"]
    check(lit["kind"] == "adff_high_0" and pad["kind"] == "adff_high_0_ce_high"
          and cells["led"]["inputs"] == dict(I=pad["outputs"]["Q"]), "LED state")
    check(all(reg["inputs"]["CLK"] == clock and reg["inputs"]["ARST"] == release
              for reg in (*regs, lit, pad)), "shared clock and release")
    q = {reg["outputs"]["Q"]: feedback.INPUT[i] for i, reg in enumerate(regs)}
    add(pairs, q, chain)
    for lamp in (0, feedback.MASK):
        signals = {**q, lit["outputs"]["Q"]: lamp, pad["outputs"]["Q"]: lamp}
        pending = [c for c in cells.values() if c["kind"].startswith("truth:") or c["kind"] == "lut"]
        check(len(pending) == 20, "combinational coverage")
        while pending:
            prior = len(pending)
            for cell in pending.copy():
                inputs = cell["inputs"]
                if not all(net in signals for net in inputs.values()):
                    continue
                order = [signals[inputs[f"I{i}"]] for i in range(len(inputs))]
                truth = ("".join(map(str, cell["params"])) if cell["kind"] == "lut"
                         else cell["kind"].split(":")[1])
                check(len(truth) == 1 << len(order), "function shape")
                signals[cell["outputs"]["O"]] = feedback.lut(int(truth[::-1], 2), order)
                pending.remove(cell)
            check(len(pending) < prior, "undriven feedback")
        check([signals[r["inputs"]["D"]] for r in regs] == feedback.expected(terminal), "feedback next")
        ce = signals[pad["inputs"]["EN"]]
        d = signals[pad["inputs"]["D"]]
        check(ce == 1 << terminal and (d & ce | lamp & ~ce) == lamp ^ ce
              and signals[lit["inputs"]["D"]] == lamp ^ ce, "same-edge LED")


def locations(cells):
    return {p for c in cells for rows in c.addresses.values() for p in rows}


def verify(out):
    locate = predictor(reference.pads(Path("/package/td.log").read_text(errors="replace")))
    fields = json.loads(Path("/fields.json").read_bytes())
    other, _, _ = feedback.read("hand", locate, fields)
    signature = [c.tables for c in feedback.chain(other)]
    text = Path("/moves/base/td/check.pnl").read_text()
    original = parse(Path("/moves/base/td/design.bit").read_bytes(), "yadan_blink")
    placed, _ = feedback.project(text, original, locate, fields)
    chain = feedback.chain(placed)
    _, regs = feedback.states(placed, "count", "xumi$sys$release")
    low, lane, _ = regs["count[0]"]
    bits = locations(chain) | set(low.addresses[f"F{lane}"])
    check(len(bits) == 400, "increment fields")
    pairs, raw, _ = read(Path("/native/increment/base/delivery"))
    image = frames(raw)
    check(all(at(image, p) == at(original, p) for p in bits), "increment image")
    check(sum(int.from_bytes(row, "big").bit_count() for row in image) == sum(at(image, p) for p in bits),
          "increment unexpected bit")
    values = {pairs[f"q{i}"][0]["outputs"]["O"]: plane for i, plane in enumerate(feedback.INPUT)}
    add(pairs, values, chain)
    check([values[pairs[f"s{i}"][0]["inputs"]["I"]] for i in range(23)]
          == [plane >> 1 for plane in feedback.INPUT], "increment outputs")
    out["increment"] = dict(states=feedback.STATES, segments=len(chain), links=5, absolute=len(bits), wrong=0)
    table_bits = locations(placed.values())
    check(len(table_bits) == 816 and bits < table_bits, "all table fields")
    out["divider"] = {}
    for case, init in json.loads(Path("/cases.json").read_bytes()).items():
        pairs, raw, report = read(Path("/native/divider", case, "delivery"))
        full(pairs, chain, init)
        controls, control_raw, control_report = read(Path("/control", case, "delivery"))
        addresses = {w["bit"] for site in control_report["device_bindings"]["switches"] for w in site["writes"]}
        for name, (cell, site) in controls.items():
            if not cell["kind"].startswith("adff_"):
                continue
            check(pairs[name][0]["name"] == cell["name"] and pairs[name][1]["pins"] == site["pins"],
                  "register placement")
            addresses.update(w["bit"] for w in site["writes"])
        check(len(addresses) == 120 and addresses.isdisjoint(table_bits), "control fields")
        data = frames(raw)
        check(changes(data, frames(control_raw)) == {p for p in table_bits if at(original, p)},
              "unrelated payload change")
        vendor = Path("/edits" if case in ("low", "high", "both", "undo") else "/moves", case)
        check(json.loads((vendor/"sample.json").read_bytes())["steps"][0]["exit_code"] == 0, "TD reload")
        actual = parse((vendor/"td/design.bit").read_bytes(), "yadan_blink")
        wrong = sum(at(data, p) != at(actual, p) for p in addresses | table_bits)
        check(wrong == 0, "wrong absolute value")
        if case == "base":
            identity, first, baseline = report["data_sha256"], raw, data
            decoded, coverage = feedback.project(text, data, locate, fields)
            check(coverage["bits"] == len(table_bits), "transmitted coverage")
            for lamp in (0, 1):
                check(not feedback.replay(decoded, "count", "xumi$sys$release", signature, lamp),
                      "transmitted feedback")
            bad = deepcopy(pairs)
            del bad["segment3"][0]["inputs"]["CI"]
            out["rejections"] = [reject("carry endpoint", full, bad, chain, init)]
            bad = deepcopy(pairs)
            pins = bad["segment1"][0]["inputs"]
            pins["A1"], pins["A2"] = pins["A2"], pins["A1"]
            out["rejections"].append(reject("input order", full, bad, chain, init))
            for p in (low.addresses[f"F{lane}"][0], chain[-1].addresses["F0"][0]):
                out["rejections"].append(reject("declaration differs from image", feedback.project,
                                                text, flip(raw, p), locate, fields))
            out["image_states"] = 2*feedback.STATES
        delta = changes(data, baseline)
        check(report["data_sha256"] == identity, "changed package")
        check(delta == changes(actual, original), "TD delta")
        if case in ("restore", "undo"):
            check(raw == first, "restore")
        out["divider"][case] = dict(absolute=len(addresses | table_bits), wrong=wrong, frames=len(data),
                                    changed=len(delta), mapping=report["mapping"], init=init,
                                    circuit_states=2*feedback.STATES)
    out["restored"] = True


if __name__ == "__main__":
    result = dict(revision=Path("/native/revision.txt").read_text().strip(), board="not_run", timing="not_verified")
    try:
        verify(result)
    finally:
        print(json.dumps(result, indent=2))
