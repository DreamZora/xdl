"""Replay the actual timing-23 PNL and its placed truth fields. Never run a vendor model."""
from collections import Counter
import json
from pathlib import Path
import re

import check as reference
from frames import check, parse, crc16, crc32
from machine import ZERO, ONE, OPEN, RX, KEY, TX, Register, run
from predict import predictor
from trees import connect, endpoints, edges
from workloads import parse as placements, truth


def circuit(text, image):
    rows, clocks, nets = endpoints(text, True)
    check(len(connect(rows, clocks)) == 47 and set(clocks.values()) == {"CLK"}, "clock paths")
    check(len(nets) == 108, "nets")
    fields = json.loads(Path("/fields.json").read_bytes())
    locate = predictor(reference.pads(Path("/package/td.log").read_text(errors="replace")))
    masks = placements(text, dict(mslices=27, lslices=27), "yadan_monitor")
    offsets = {}
    origin = locate("x1y56z0")[0]
    occupied = set()
    for site, (_, declared) in masks.items():
        z = site[-1]
        shift = locate(site[:-1]+"0")[0]-origin
        for key, value in declared.items():
            if z in "01" and key == "F0":
                addresses = locate(site)
            else:
                addresses = [p+shift for p in fields[f"z{z}_{key}"]]
            check(not occupied.intersection(addresses), "overlapping tables")
            occupied.update(addresses)
            offsets[site, key] = addresses
            check(truth(image, addresses) == value, "wrong table row")
    check(len(occupied) == 149*16, "field coverage")

    objects = {}
    for chunk in text.split("\n\tinstance ")[1:]:
        body = chunk.split("\n\t}")[0]
        name = body.splitlines()[0].strip()
        location, = re.findall(r"location (x\d+y\d+)_(\d+);", body)
        model, = re.findall(r"model (\w+);", body)
        attrs = dict(re.findall(r"^\s+(\w+)[:=](.+)$", body, re.M))
        objects[name] = model, *location, attrs, {}
    ground = []
    ends = 0
    for net, body in nets.items():
        pairs = edges(body)
        pred = {a for a, _ in pairs}
        succ = {b for _, b in pairs}
        if any(a.endswith(".gnd") for a in pred):
            ground.append(net)
        route = {n for n in pred|succ if ".pad[" in n or ".slice[" in n}
        for name, pin, x, y in re.findall(r"^\s*([^,\s]+), (\w+(?:\[\d+\])?), \[(\d+),(\d+)\] ;$", body, re.M):
            model, tile, z, attrs, pins = objects[name]
            check(tile == f"x{x}y{y}" and pin not in pins, "site pin")
            pins[pin] = net
            kind = "pad" if model == "iol" else "slice"
            terminal = f"{tile}.{kind}[{z}].{pin}"
            if pin == "di" and attrs["LOCATION"] == "P34":
                check(f"{tile}.inck_{z}" in pred-succ, "clock root")
                continue
            if pin.startswith(("q", "f", "di")):
                check(terminal in pred-succ, "driver")
            else:
                check(terminal in succ-pred, "sink")
                ends += 1
            route.remove(terminal)
        check(not route, "missing terminal")
    check(ends == 460, "physical sinks")
    pads = {a["LOCATION"]: (a, p) for k, _, _, a, p in objects.values() if k == "iol"}
    check(set(pads) == {"P34", "P50", "P52", "P54"}, "pads")
    clk = pads["P34"][1]["di"]
    gnd, = ground
    alias = {gnd: ZERO, pads["P50"][1]["di"]: KEY, pads["P54"][1]["di"]: RX}
    regs = {}
    luts = []
    muxes = Counter()
    for model, tile, z, attrs, pins in objects.values():
        if model not in ("mslice", "lslice"):
            continue
        site = tile+"z"+z
        for n in range(2):
            port = f"q[{n}]"
            if port in pins:
                check(attrs["CLKMUX"] == "CLK" and pins["clk"] == clk and attrs["DFFMODE"] == "FF" and
                      attrs["SRMODE"] == "ASYNC" and attrs["CEMUX"] in ("1", "CE"), "register controls")
                reset = alias.get(pins["sr"], pins["sr"])
                check(attrs["SRMUX"] == ("INV" if reset == KEY else "SR"), "reset polarity")
                gate = pins["ce"] if attrs["CEMUX"] == "CE" else ONE
                source = attrs[f"REG{n}_SD"]
                muxes[source] += 1
                if source == "MI":
                    d = pins.get(f"mi[{n}]", OPEN)
                    d = alias.get(d, d)
                else:
                    check(source in ("F", "FX"), "register input")
                    d = site+source+str(n)
                regs[pins[port]] = Register(d, reset, int(attrs[f"REG{n}_REGSET"] == "SET"), gate)
            if (site, "F"+str(n)) in offsets:
                luts.append((site, n, model, attrs, pins))
    attrs, p = pads["P52"]
    check(dict(DO_DFFMODE="FF", DO_REGSET="SET", OUTCEMUX="CE", OUTRSTMUX="RST",
               OUTSCLKMUX="CLK", SRMODE="ASYNC").items() <= attrs.items() and p["osclk"] == clk, "TX pad")
    regs[TX] = Register(p["do[0]"], p["rst"], 1, p["ce"])
    check(muxes == dict(MI=6, F=60, FX=6) and len(regs) == 73, "register sources")
    return regs, luts, offsets


def functions(luts, offsets, image, reverse):
    result = {}
    alias = {}

    def table(site, key):
        return truth(image, offsets[site, key])

    for site, lane, model, attrs, pins in luts:
        fx = attrs.get("MSFXMUX") == "ON"
        if fx and lane:
            continue
        name = site+("FX" if fx else "F")+str(lane)
        port = ("fx" if fx else "f")+f"[{lane}]"
        if port in pins:
            alias[pins[port]] = name
        if fx:
            keys = [f"{p}[{i}]" for i in (0, 1) for p in "abcd"]+["mi[0]"]
            parts = [table(site, "F"+str(i)) for i in (0, 1)]
            word = [parts[(i >> 8) ^ reverse] >> ((i >> (((i >> 8) ^ reverse)*4)) & 15) & 1
                    for i in range(512)]
        else:
            wide = model == "lslice"
            keys = [f"{p}[{lane}]" for p in ("abcde" if wide else "abcd")]
            value = table(site, "F"+str(lane))
            if wide:
                check(attrs[f"LSFMUX{lane}"] == "FUNC5", "L output")
                value |= table(site, "G"+str(lane)) << 16
            word = [value >> i & 1 for i in range(1 << len(keys))]
        for i, key in reversed(list(enumerate(keys))):
            if key not in pins:
                check(all(v == word[j ^ (1 << i)] for j, v in enumerate(word)), "missing active input")
                word = [v for j, v in enumerate(word) if not j >> i & 1]
                keys.pop(i)
        result[name] = ([pins[k] for k in keys], word)
    check(len(result) == 88 and len(alias) == 32, "function coverage")
    return {k: ([alias.get(v, v) for v in inputs], word) for k, (inputs, word) in result.items()}, alias


def evaluate(regs, luts, offsets, image, reverse=False):
    gates, alias = functions(luts, offsets, image, reverse)
    resolved = {q: Register(alias.get(r.data, r.data), r.reset, r.value, alias.get(r.enable, r.enable))
                for q, r in regs.items()}
    return resolved, gates


def recover_input(text, raw):
    # Only the new unmodified physical implementation exports route.v.
    # A reload from PNL alone would not preserve the constant assignment.
    probe = Path("/probe")
    check((probe/"design.pnl").read_text().split("Pnl Version:")[1] == text.split("Pnl Version:")[1],
          "probe wiring")
    check((probe/"design.bit").read_bytes().split(b"\n\n", 1)[1] == raw.split(b"\n\n", 1)[1],
          "probe transfer")
    primitives = re.findall(r"EG_PHY_MSLICE #\([^;]*\);", (probe/"route.v").read_text())
    cell, = [s for s in primitives if re.search(r"\.q\(\{[^,]+,primed\}\)", s)]
    check(re.search(r"\.mi\(\{open_n\d+,1'b1\}\)", cell), "no documented MI drive")


def corrupt(raw, addresses):
    header, _, body = raw.partition(b"\n\n")
    blocks = []
    pos = 0
    while pos < len(body):
        start = pos + 2
        pos = start + int.from_bytes(body[pos:start], "big")//8
        blocks.append(bytearray(body[start:pos]))
    for address in addresses:
        frame, bit = divmod(address, 3904)
        part = blocks[13+frame]
        part[bit//8] ^= 128 >> (bit%8)
        prefix = blocks[12] if frame == 0 else b""
        part[488:490] = crc16(prefix + part[:488]).to_bytes(2, "big")
    transfer = b"".join((8*len(b)).to_bytes(2, "big")+b for b in blocks)
    for label, data in ((b"Bitstream CRC", b"".join(blocks)), (b"Transfer CRC", transfer)):
        header = re.sub(rb"(?<=# "+label+rb": )[01]{32}", f"{crc32(data):032b}"[::-1].encode(), header)
    return parse(header + b"\n\n" + transfer, "yadan_monitor")


def failures(raw, regs, luts, offsets):
    # The routed 624 equality decodes the last two phase bits as 00.
    # Alter just these two lines to compare 01 instead, yielding 626 clocks.
    matches = [(site, lane) for site, lane, _, _, pins in luts
               if pins.get(f"a[{lane}]") == "sender/phase[0]"
               and pins.get(f"b[{lane}]") == "sender/phase[1]"
               and pins.get(f"f[{lane}]") == "sender/used_reg[0]_syn_8"]
    (site, lane), = matches
    field = offsets[site, f"F{lane}"]
    bad = corrupt(raw, field[12:14])
    state, logic = evaluate(regs, luts, offsets, bad)
    baud = run(state, logic, open_input=1, first_only=True)
    check(baud["tick"] == 59257 and baud["actual"] == 0, "baud fault")
    state, logic = evaluate(regs, luts, offsets, parse(raw, "yadan_monitor"))
    silent = run(state, logic, open_input=1, first_only=True, rx_high=True)
    check(silent["tick"] == 109757 and silent["actual"] == 0, "lost RX fault")
    return dict(baud=baud, rx_stuck_high=silent)


def main():
    raw = Path("/image.bit").read_bytes()
    text = Path("/design.pnl").read_text()
    image = parse(raw, "yadan_monitor")
    regs, luts, offsets = circuit(text, image)
    missing = [q for q, reg in regs.items() if reg.data == OPEN]
    check(missing == ["primed"], "unconnected input")
    report = dict(frames=len(image), tables=len(offsets), registers=len(regs), unconnected_mi=missing,
                  clock_terminals=47, receivers=460, board="not_run", timing="not_checked")
    for reverse in (False, True):
        state, logic = evaluate(regs, luts, offsets, image, reverse)
        if reverse:
            report["reversed_fx"] = [run(state, logic, open_input=v, first_only=True) for v in (0, 1)]
        else:
            report["open"] = run(state, logic)
            report["low"] = run(state, logic, open_input=0, first_only=True)
            recover_input(text, raw)
            report["mi_confirmed_by_route"] = run(state, logic, open_input=1)
    verified = report["mi_confirmed_by_route"]
    check(not verified["wrong"] and not verified["unknown"] and
          verified["words"] == "00 00 01 E1 02 00 00 00".split(), "wire feedback")
    check(report["open"]["unknown"] == 2500 and report["open"]["first_unknown"]["tick"] == 109757
          and report["low"]["tick"] == 109757 and all(v["tick"] == 9 for v in report["reversed_fx"]),
          "hypothesis outcomes")
    report["faults"] = failures(raw, regs, luts, offsets)
    fresh = parse(Path("/image.bit").read_bytes(), "yadan_monitor")
    check(image == fresh and run(*evaluate(regs, luts, offsets, fresh), open_input=1) == verified, "restore")
    report["restored"] = True
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
