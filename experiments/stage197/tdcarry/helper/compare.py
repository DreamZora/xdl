"""Verify both consumers from bytes, then trace actual nets and both sampled states."""
import json
import os
from pathlib import Path
import tomllib

import edit
import feedback
import logic
import paths
import routes
from fanout import flip
from frames import check, parse
from pins import at, changes
from projection import frames
from readback import payload, reject
from tiles import split as split_name
from workloads import truth


def add_helper(plan, fields):
    origin = "x3y2_q1"
    check(plan["signals"][origin] == "q0", "origin identity")
    seed = "x3y1_b4"
    check(plan["paths"][seed] == [seed, "x3y2_s1beg0"] and
          plan["target"][seed] == ["segment0", "data0", origin, "q0"], "seed branch")
    for node in plan["paths"][seed]:
        check(plan["active"][node] == fields[node], "different carry seed")
    branch = "x3y2_d1"
    plan["target"][branch] = ["helper", "d", origin, "q0"]
    trail = []
    node = branch
    while node != origin:
        check(node not in plan["active"], "branch collision")
        src, settings = fields[node]
        trail.append(node)
        plan["active"][node] = src, settings
        plan["choices"][node] = {src:settings}
        node = src
    check(len(trail) == 3, "helper fanout")
    plan["paths"][branch] = trail


def register_field(locate):
    # Use two isolated selector controls, not the production site writes or DUT.
    direct = payload(Path("/direct.bit").read_bytes())
    through = payload(Path("/through.bit").read_bytes())
    address, = changes(direct, through)
    return address+locate("x3y2z0")[0]-locate("x1y56z0")[0], at(through, address)


def sample(data, choice, rows):
    point, level = choice
    check(at(data, point) == level, "not local F")
    check(truth(data, rows) == 0x00ff, "D inversion")


def mapped(pairs, design, choice, rows, split, init, terminal):
    # Re-evaluate the 23 lanes from the actual cells. No pulse, sum or
    # enabled LED state is supplied from the intended divider.
    cells = {cell["name"]:cell for cell, _ in pairs.values()}
    seed, first = pairs["segment0"]
    helper, local = pairs["helper"]
    source = cells["count[0]"]
    driver = source["outputs"]["Q"]
    check(first["resources"] == ["segment0"] and local["resources"] == ["helper"], "exclusive sites")
    check(first["pins"]["data0"] == "x3y1_b4" and local["pins"] == dict(d="x3y2_d1", f="d0"),
          "local path")
    check(helper["kind"] == "truth:10" and helper["inputs"] == {"I0":driver} and
          source["inputs"]["D"] == helper["outputs"]["O"], "separate low sum")
    check(seed["inputs"]["CI" if split else "A0"] == driver, "seed net")
    check(len(first["writes"]) == 64 and {w["bit"] for w in first["writes"]} ==
          {p for block in design[0].addresses.values() for p in block}, "first segment owner")
    check(len(local["writes"]) == 16 and {w["bit"] for w in local["writes"]} == set(rows),
          "helper owner")
    site = pairs["x3y2z0q1_"+("load" if init&1 else "clear")][1]
    check(dict(bit=choice[0], value=bool(choice[1])) in site["writes"] and
          site["pins"]["data"] == "d0", "register owner")
    if not split:
        unused = seed["outputs"]["Q0"]
        check(all(unused not in c["inputs"].values() for c in cells.values()), "unused low sum")
    else:
        check("sum0" not in first["pins"] and "Q2" not in seed["outputs"], "phantom output")

    clock, reset = (cells[name]["outputs"]["O"] for name in ("clk","key_n"))
    ground = pairs["gnd"][0]
    check(ground["kind"] == "truth:0", "ground")
    clear = ground["outputs"]["O"]
    for i in range(2):
        stage = cells[f"xumi$sys$release[{i}]"]
        check(stage["kind"] == "adff_low_1" and stage["inputs"] == dict(CLK=clock, D=clear, ARST=reset),
              "reset chain")
        clear = stage["outputs"]["Q"]
    regs = [cells[f"count[{i}]"] for i in range(23)]
    lit, pad = cells["lit"], cells["pad"]
    check(all(r["inputs"]["CLK"] == clock and r["inputs"]["ARST"] == clear for r in (*regs, lit, pad)),
          "release input")
    check(all(r["kind"] == f"adff_high_{(init >> i) & 1}" for i, r in enumerate(regs)), "initial value")
    check(lit["kind"] == "adff_high_0" and pad["kind"] == "adff_high_0_ce_high"
          and pad["outputs"]["Q"] == cells["led"]["inputs"]["I"], "lamp")
    outputs = {name for name,c in cells.items() if c["kind"] == "output"}
    if len(outputs) > 1:
        check(outputs == {"led"} | {f"q[{i}]" for i in range(23)} and
              all(cells[f"q[{i}]"]["inputs"]["I"] == reg["outputs"]["Q"] for i, reg in enumerate(regs)),
              "observation outputs")
    q = {reg["outputs"]["Q"]: feedback.INPUT[i] for i, reg in enumerate(regs)}
    offset = int(split)
    carry = driver if split else None
    for i, block in enumerate(design):
        cell, location = pairs[f"segment{i}"]
        width = 4 if i else 3-int(split)
        entry = "in" if i or split else "1"
        exit_mode = "out" if i<5 else "sum"
        check(cell["kind"] == f"adder:{width}:a:{entry}:{exit_mode}" and
              (location["x"], location["y"]) == block.xyz[:2] and cell["inputs"].get("CI") == carry,
              "adder position or carry")
        level = feedback.MASK if carry is None else q[carry]
        for n in range(width):
            net = cell["inputs"][f"A{n}"]
            check(net == regs[offset]["outputs"]["Q"], "operand order")
            q[cell["outputs"][f"Q{n}"]] = q[net] ^ level
            level &= q[net]
            offset += 1
        carry = cell["outputs"].get("QCO")
        if carry is not None:
            q[carry] = level
    check(offset == 23 and carry is None, "carry extent")
    count = feedback.expected(terminal)
    for lamp in (0,feedback.MASK):
        signals = dict(q)
        signals[lit["outputs"]["Q"]] = signals[pad["outputs"]["Q"]] = lamp
        pending = [c for c in cells.values() if c["kind"] == "lut" or c["kind"].startswith("truth:")]
        check(len(pending) == 21, "logic inventory")
        while pending:
            prior = len(pending)
            for cell in pending.copy():
                inputs = cell["inputs"]
                if not all(net in signals for net in inputs.values()):
                    continue
                args = [signals[inputs[f"I{i}"]] for i in range(len(inputs))]
                bits = ("".join(map(str,cell["params"])) if cell["kind"] == "lut"
                        else cell["kind"].split(":")[1])
                check(len(bits) == 1 << len(args), "table size")
                signals[cell["outputs"]["O"]] = feedback.lut(int(bits[::-1],2),args)
                pending.remove(cell)
            check(len(pending) < prior, "unresolved input")
        check([signals[r["inputs"]["D"]] for r in regs] == count, "next count")
        ce = signals[pad["inputs"]["EN"]]
        d = signals[pad["inputs"]["D"]]
        check(ce == 1 << terminal and (d & ce | lamp & ~ce) == lamp ^ ce
              and signals[lit["inputs"]["D"]] == lamp ^ ce, "same-edge LED")
    return len(outputs)-1


def verify(fields, text, profiles, locate, report):
    split = "HELPER_SPLIT" in os.environ
    revision = Path("/native-dut/revision.txt").read_text().strip()
    prior = tomllib.loads(Path("/prior/device.toml").read_text())
    known = {w["bit"] for s in prior["sites"]+prior["switches"] for w in s.get("writes", [])}
    known.update(prior["modes"]["ten"]["nodes"][0]["offsets"])
    check(len(known) == 2927, "previous coverage")
    plan, _ = paths.analyze(tomllib.loads(Path("/before/device.toml").read_text()), text, profiles, locate, True)
    check(len(plan["paths"]) == 73 and len(plan["active"]) == 185, "prior path census")
    add_helper(plan, fields)
    added = {p:v for node in plan["paths"]["x3y2_d1"] for p,v in fields[node][1].items()}
    check(known.isdisjoint(added) and len(added) == 32, "additional coverage")
    selector = register_field(locate)
    report.update(revision=revision, split=split, board="not_run", timing="not_verified", cases={})
    fields = json.loads(Path("/fields.json").read_bytes())
    hand, _, _ = feedback.read("hand", locate, fields)
    signature = [s.tables for s in feedback.chain(hand)]
    for name, (key, init, clock, changed) in json.loads(Path("/cases.json").read_bytes()).items():
        root = Path("/native-dut", name, "delivery")
        raw = (root/"image.bit").read_bytes()
        data = frames(raw)
        old = frames(Path("/baseline", name, "delivery/image.bit").read_bytes())
        check(changes(data,old) == {p for p,v in added.items() if v}, "unexpected write")
        vendor = Path("/vendor",name)
        reference = parse((vendor/"design.bit").read_bytes(), "yadan_blink")
        check(all(at(reference, p) == at(data,p) for p in known | added.keys()), "TD mismatch")
        decoded, values = routes.decode(plan,data,profiles,locate)
        check((decoded,values) == routes.decode(plan,reference,profiles,locate), "route mismatch")
        check(len(values) == 1979 and len(decoded) == 188, "route coverage")
        actual = (vendor/"check.pnl").read_text()
        cells, _ = feedback.project(actual, data, locate, fields)
        _, regs = feedback.states(cells, "count", "xumi$sys$release", init)
        low, lane, source = regs["count[0]"]
        check(source == "F" and low.xyz == (3,2,0) and lane == 1 and low.pins["d[1]"] == "count[0]",
              "low-bit local sample")
        rows = low.addresses["F1"]
        sample(data, selector, rows)
        terminal = edit.INTERVAL[key]-1
        for lamp in (0,1):
            check(not feedback.replay(cells, "count", "xumi$sys$release", signature, lamp, terminal, init),
                  "physical replay")
        pairs, _, receipt = logic.read(root)
        if split:
            pins = {cell["name"]:site["pad"] for cell,site in pairs.values()
                    if cell["kind"] in ("input","clock","output")}
            check(pins == receipt["pins"] == {"clk":"34", "key_n":"50", "led":"23"}, "actual pins")
            check(len(pairs) == 57 and len(receipt["device_bindings"]["sites"]) == 80, "tap removal")
            check(raw == Path("/explicit",name,"delivery/image.bit").read_bytes(), "explicit image bytes")
            report.update(pins=pins, cells=len(pairs), equal_explicit=True)
        nets = routes.actual(root, receipt, pairs, plan, decoded)
        check(nets == 47, "data net count")
        probes = mapped(pairs, feedback.chain(cells), selector, rows, split, init, terminal)
        if name == "base":
            original, start, initial, baseline = raw, data, reference, receipt["data_sha256"]
            report["faults"] = [
                reject("not local F", sample, flip(raw, selector[0]), selector, rows),
                reject("D inversion", sample, flip(raw, rows[7]), selector, rows)]
            reversed_pins = [rows[(i & 3) | ((i & 4) << 1) | ((i & 8) >> 1)] for i in range(16)]
            check(truth(data, reversed_pins) == 0x0f0f, "C inversion control")
            report["faults"].append(reject("D inversion", sample, data, selector, reversed_pins))
            for node in ("x3y1_b4", "x3y2_d1"):
                x,y,kind = split_name(node)
                code = plan["active"][node][1]
                origin = locate(f"x{x}y{y}z0")[0]
                pos = next(p for p in code if all({origin+k:v for k,v in choice.items()} !=
                           (code | {p:1-code[p]}) for choice in profiles[kind].values()))
                report["faults"].append(reject("selector code", routes.decode, plan, flip(raw,pos), profiles, locate))
        check(baseline == receipt["data_sha256"], "changed package")
        check(changes(data,start) == changes(reference,initial) and len(changes(data,start)) == changed, "delta")
        if name == "restore":
            report["restored"] = True
            check(raw == original, "restore")
        report["cases"][name] = dict(clock=clock, key=key, init=init, changed=changed, nets=nets,
                                      selected=len(decoded), absolute=len(known | added.keys()),
                                      wrong=0, additional=len(added), probes=probes,
                                      circuit_states=2*feedback.STATES, physical_states=2*feedback.STATES)
