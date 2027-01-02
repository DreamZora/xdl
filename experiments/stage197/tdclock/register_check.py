"""Independent placement census, field binding and replay for divider control observations."""
from copy import deepcopy
from pathlib import Path
import json
import re
import sys
import tomllib

import check as reference
from divider import accessors, EDITS
from frames import check, parse
from fanout import flip
from predict import predictor
from trees import endpoints, edges
from projection import frames
from pins import at, changes
from readback import reject
from same import body

ORIGINAL = Path("/original.pnl").read_text()
CASES = json.loads(Path("/cases.json").read_bytes())
SYNC = "xumi$sys$release"


def census():
    _, terms, nets = endpoints(ORIGINAL, True)
    positions = {}
    for name, net in nets.items():
        for a, b in edges(net):
            hit = re.fullmatch(r"(x\d+y\d+)\.slice\[([0-3])\]\.q\[([01])\]", a)
            if not hit:
                continue
            tile, z, lane = hit.groups()
            check(b == f"{tile}.q{2*int(z)+int(lane)}", "output lane")
            check(name not in positions, "duplicate state")
            positions[name] = tile, int(z), int(lane)
    required = {f"count[{i}]" for i in range(23)} | {"led_dup_3", SYNC+"[0]", SYNC+"[1]"}
    check(set(positions) == required and len(set(positions.values())) == 26, "state census")
    assigned = {f"{tile}.slice[{z}].clk" for tile, z, _ in positions.values()}
    check(assigned == {pin for pin, _ in accessors()} and assigned < set(terms), "clock taps")
    check(positions[SYNC+"[0]"] == ("x15y8", 1, 0) and positions[SYNC+"[1]"] == ("x15y8", 1, 1),
          "release placement")
    check(positions["led_dup_3"] == ("x2y2", 0, 0), "lamp placement")
    return positions, nets


def training():
    locate = predictor(reference.pads(Path("/package/td.log").read_text(errors="replace")))
    fields = json.loads(Path("/controls.json").read_bytes())
    def position(tile, z, lane):
        shift = locate(tile+"z0")[0] - locate("x1y56z0")[0]
        rows = fields[str(z)]
        return [(p+shift, v) for p, v in (*rows[:3], rows[4+lane])]
    return position


def generate(report):
    table = tomllib.loads(Path("/clock/device.toml").read_text())
    retained = {"source", "spine0", "spine3"}
    for edge in table["switches"]:
        retained.update((edge["from"], edge["to"]))
    clock = {w["bit"] for edge in table["switches"] for w in edge["writes"]}
    check(len(clock) == 52, "clock inventory")
    sites = []
    pads = {}
    wires = set(retained)
    resources = set()

    def add(name, mode, pins, fields=(), *, pad=None, xy=(0, 0), resource=None):
        resources.add(resource or name)
        wires.update(pins.values())
        literals = ",".join(f'{k}="{v}"' for k, v in pins.items())
        settings = ",".join(f"{{bit={p},value={json.dumps(bool(v))}}}" for p, v in fields)
        binding = "" if pad is None else f'pad="{pad}",'
        sites.append(f'{{name="{name}",mode="{mode}",x={xy[0]},y={xy[1]},resources=["{resource or name}"],'
                     f'{binding}pins={{{literals}}},writes=[{settings}]}}')

    for name, pad, mode in (("clk","34","ref"), ("key_n","50","entry"),
                            ("tick","tick","entry"), ("led","23","exit")):
        add(name, mode, {"p":"source" if name == "clk" else name}, pad=pad)
        pads[name] = pad
    for i in range(23):
        for role in "dq":
            name = f"{role}{i}"
            add(name, "entry" if role == "d" else "exit", {"p": name}, pad=name)
            pads[f"{role}[{i}]"] = name
    add("gnd", "ground", {"p": "zero"})
    add("toggle", "toggle", dict(a="tick", b="lit", p="lit_next"))
    add("invert", "invert", dict(a="lit", p="pad_next"))
    add("P23", "replica", dict(pulse="spine3", data="pad_next", stored="led", clear="release", gate="tick"))
    positions, _ = census()
    position = training()
    active = set()
    for name, (tile, z, lane) in positions.items():
        fields = position(tile, z, lane)
        active.update(p for p, _ in fields)
        sync = name.startswith(SYNC)
        if sync:
            d, q = ("zero","stage") if lane == 0 else ("stage","release")
        elif name == "led_dup_3":
            d, q = "lit_next", "lit"
        else:
            n = int(name[6:-1])
            d, q = f"d{n}", f"q{n}"
        site = f"{tile}z{z}q{lane}"
        for val in ((1,) if sync else (0,) if q == "lit" else (0, 1)):
            mode = "raw" if sync else "load" if val else "clear"
            bits = [(p, base ^ value) for (p, base), value in zip(fields, (0, 1, int(sync), val), strict=True)]
            pins = dict(pulse=tile+"ml"[z//2], data=d, stored=q, clear="key_n" if sync else "release")
            xy = re.fullmatch(r"x(\d+)y(\d+)", tile).groups()
            add(site+"_"+mode, mode, pins, bits, resource=site, xy=xy)
    check(len(active) == 68 and clock.isdisjoint(active), "register footprint")
    original = Path("/clock/device.toml").read_text()
    start = original.index("wires=")
    end = original.index("switches=")
    text = original[:start].replace('"register"', '"register","fixed"').replace("tap-1", "state-1")
    text += f"wires={json.dumps(sorted(wires))}\nresources={json.dumps(sorted(resources))}\nsites=[\n"
    text += ",\n".join(sites)+"\n]\n"+original[end:]
    modes = ['ground={role="fixed",inputs=[],output="p",truth="0"}',
             'toggle={role="fixed",inputs=["a","b"],output="p",truth="0110"}',
             'invert={role="fixed",inputs=["a"],output="p",truth="10"}']
    for mode in ("raw", "clear", "load", "replica"):
        high = json.dumps(mode != "raw")
        val = json.dumps(mode in ("raw", "load"))
        enable = ',enable={pin="gate",active_high=true},priority="reset"' if mode == "replica" else ""
        modes.append(f'{mode}={{role="register",clock="pulse",input="data",output="stored",edge="rising",'
                     f'async_reset={{pin="clear",active_high={high},value={val}}}{enable}}}')
    text = text.replace("[recipe]", "\n".join(modes)+"\n[recipe]")
    with Path("/model/device.toml").open("x") as dst:
        dst.write(text)
    for key in EDITS:
        request = json.loads(Path("/clock", key+".json").read_bytes())
        with Path("/model", key+".json").open("x") as dst:
            json.dump(dict(request, pins=pads), dst)
    report.update(states=len(positions), controls=len(active), clock=len(clock), pad=1, variants=len(CASES))


def edit(init, positions):
    result = ORIGINAL
    for i in range(23):
        if init >> i & 1:
            tile, z, lane = positions[f"count[{i}]"]
            end = result.index(f"\n\t\tlocation {tile}_{z};")
            start = result.rindex("\n\tinstance ", 0, end)
            block = result[start:end]
            key = f"REG{lane}_REGSET:"
            check(block.count(key+"RESET") == 1, "reset attribute")
            result = result[:start] + block.replace(key+"RESET", key+"SET") + result[end:]
    return result


def inspect_reference(text, positions, nets, init):
    check(len(positions) == 26, "state count")
    attrs = {}
    for block in text.split("\n\tinstance ")[1:]:
        body_text = block.split("\n\t}")[0]
        match = re.search(r"location (x\d+y\d+)_(\d+);", body_text)
        if match:
            attrs[match[1], int(match[2])] = dict(re.findall(r"^\s+(\w+)[:=](.+)$", body_text, re.M))
    for name, (tile, z, lane) in positions.items():
        item = attrs[tile, z]
        sync = name.startswith(SYNC)
        reset = "key_n_dup_1" if sync else SYNC+"[1]"
        check(item["CLKMUX"] == "CLK" and item["DFFMODE"] == "FF" and item["SRMODE"] == "ASYNC"
              and item["SRMUX"] == ("INV" if sync else "SR") and item["CEMUX"] == "1", "slice controls")
        check(any(end == f"{tile}.slice[{z}].sr" for _, end in edges(nets[reset])), "SR source")
        val = sync or (name.startswith("count") and init >> int(name[6:-1]) & 1)
        check(item[f"REG{lane}_REGSET"] == ("SET" if val else "RESET"), "reset data")
    for net, lane in (("_al_n0", 0), (SYNC+"[0]", 1)):
        check(any(end == f"x15y8.slice[1].mi[{lane}]" for _, end in edges(nets[net])), "chain D")
    pad = attrs["x1y0", 3]
    check(dict(LOCATION="P23", DO_DFFMODE="FF", DO_REGSET="RESET", OUTCEMUX="CE",
               OUTRSTMUX="RST", OUTSCLKMUX="CLK", SRMODE="ASYNC").items() <= pad.items(), "pad mode")
    check(attrs["x2y2", 0]["LUT0"] == "(D*~(C)+~(D)*C)"
          and all(attrs["x2y1", 2][key] == "(~(D))" for key in ("LUTF0", "LUTG0")), "replica functions")
    for name, target in (("led_dup_3", "x2y2.slice[0].d[0]"), ("tick", "x2y2.slice[0].c[0]"),
                         ("led_dup_3", "x2y1.slice[2].d[0]"), ("lit_n2", "x1y0.pad[3].do[0]"),
                         ("tick", "x1y0.pad[3].ce"), (SYNC+"[1]", "x1y0.pad[3].rst")):
        check(any(end == target for _, end in edges(nets[name])), "replica inputs")


def trace(cells, init):
    by_name = {c["name"]: c for c in cells}
    get = lambda name: by_name[name]["outputs"]["O"]
    one = lambda kind: next(c for c in cells if c["kind"] == kind)
    first = by_name[SYNC+"[0]"]
    check(SYNC+"[1]" in by_name, "missing release")
    second = by_name[SYNC+"[1]"]
    clock = get("clk")
    for c, d in ((first, one("truth:0")["outputs"]["O"]), (second, first["outputs"]["Q"])):
        check(c["kind"] == "adff_low_1" and c["inputs"] == {"D": d, "CLK": clock, "ARST": get("key_n")},
              "release wiring")
    local = second["outputs"]["Q"]
    for i in range(23):
        reg = by_name[f"count[{i}]"]
        check(reg["inputs"]["ARST"] == local, "local assertion")
        check(reg["kind"] == f"adff_high_{init>>i&1}" and reg["inputs"]["D"] == get(f"d[{i}]")
              and reg["inputs"]["CLK"] == clock and reg["outputs"]["Q"] == by_name[f"q[{i}]"]["inputs"]["I"],
              "counter lane")
    lamp, pad = by_name["lit"], by_name["pad"]
    xor, inv = one("truth:0110"), one("truth:10")
    q = lamp["outputs"]["Q"]
    check(set(xor["inputs"].values()) == {get("tick"), q} and inv["inputs"] == {"I0": q}, "feedback")
    check(lamp["kind"] == "adff_high_0" and lamp["inputs"] == dict(CLK=clock, ARST=local, D=xor["outputs"]["O"]),
          "lamp path")
    check(pad["kind"] == "adff_high_0_ce_high" and
          pad["inputs"] == dict(CLK=clock, ARST=local, D=inv["outputs"]["O"], EN=get("tick"))
          and pad["outputs"]["Q"] == by_name["led"]["inputs"]["I"], "registered pad")


def faults(cells):
    reasons = []
    for name, key, driver, kind in (("count[0]", "ARST", "key_n", "local assertion"),
                                    ("count[1]", "ARST", SYNC+"[0]", "local assertion"),
                                    (SYNC+"[1]", "D", SYNC+"[1]", "release wiring"),
                                    ("pad", "D", "lit", "registered pad"),
                                    ("pad", "EN", "key_n", "registered pad")):
        broken = deepcopy(cells)
        indexed = {c["name"]: c for c in broken}
        indexed[name]["inputs"][key] = next(iter(indexed[driver]["outputs"].values()))
        reasons.append(reject(kind, trace, broken, 0))
    reasons.append(reject("missing release", trace, [c for c in cells if c["name"] != SYNC+"[1]"], 0))
    trace(cells, 0)
    return reasons


def read(data, controls, clock):
    for p, value in controls.items():
        check(at(data, p) == value, "reset control")
    check(changes(data, clock) == {p for p, v in controls.items() if v}, "unrelated change")


def compare(report):
    positions, nets = census()
    position = training()
    for key, init in CASES.items():
        which = key if key in EDITS else "base"
        root = Path("/native", key, "delivery")
        receipt = json.loads((root/"report.json").read_bytes())
        check(receipt["timing"] == "not_verified" and receipt["board"] == "not_run", "boundary")
        layout = json.loads((root/"layout.json").read_bytes())
        cells = json.loads((root/"circuit.json").read_bytes())["cells"]
        trace(cells, init)
        binding = receipt["device_bindings"]
        sites = {c["name"]: binding["sites"][n] for c, n in zip(cells, layout["sites"], strict=True)}
        check(sites["pad"]["name"] == "P23" and sites["pad"]["pins"]["pulse"] == "spine3", "output clock")
        controls = {}
        for name, (tile, z, lane) in positions.items():
            reg = sites["lit" if name == "led_dup_3" else name]
            check(reg["name"].startswith(f"{tile}z{z}q{lane}_") and
                  reg["pins"]["pulse"] == tile+"ml"[z//2], "state placement")
            sync = int(name.startswith(SYNC))
            preset = init >> int(name[6:-1]) & 1 if name.startswith("count") else sync
            for (p, v), wanted in zip(position(tile, z, lane), [0, 1, sync, preset], strict=True):
                check(controls.setdefault(p, v ^ wanted) == v ^ wanted, "opposed control")
        check(len(controls) == 68, "distinct controls")
        raw = (root/"image.bit").read_bytes()
        data = frames(raw)
        clock = frames(Path("/clock", which, "delivery/image.bit").read_bytes())
        read(data, controls, clock)
        expected = edit(init, positions)
        inspect_reference(expected, positions, nets, init)
        if key == "base":
            identity, first, baseline = receipt["data_sha256"], raw, data
            report["faults"] = faults(cells)
            for offset in (0, 1, 2, 3):
                addr = position(*positions["count[0]"])[offset][0]
                report["faults"].append(reject("reset control", read, flip(raw, addr), controls, clock))
        check(receipt["data_sha256"] == identity, "device changed")
        moved = changes(data, baseline)
        summary = report[key] = dict(changed=len(moved), sites=14, states=26, reset_bits=len(controls))
        if key not in EDITS:
            check(len(moved) == init.bit_count(), "changed register count")
        if key in ("restore","undo"):
            check(raw == first, "restoration")
        if Path("/inputs").exists():
            if key not in EDITS:
                for ext, contents in (("pnl", expected.encode()), ("adc", Path("/adc").read_bytes())):
                    with Path("/inputs", key+"."+ext).open("xb") as stream:
                        stream.write(contents)
            continue
        vendor = Path("/moves" if key in EDITS else "/edits", key)
        check(json.loads((vendor/"sample.json").read_bytes())["steps"][0]["exit_code"] == 0 and
              not re.search("error:|warning:", (vendor/"td.log").read_text(errors="replace"), re.I), "TD reload")
        received = (vendor/"td/check.pnl").read_text()
        if key not in EDITS:
            check(body(received) == body(expected), "changed wiring")
        inspect_reference(received, positions, endpoints(received, True)[2], init)
        actual = parse((vendor/"td/design.bit").read_bytes(), "yadan_blink")
        if key == "base":
            reference_image = actual
        # Read all selected and inactive clock controls from the independently
        # audited clock-only graph. Check every absolute address, including zero.
        prior = json.loads(Path("/clock", which, "delivery/report.json").read_bytes())
        fields = {w["bit"] for s in prior["device_bindings"]["switches"] for w in s["writes"]}
        check(len(fields) == 52 and fields.isdisjoint(controls), "distinct clock bits")
        points = fields | controls.keys()
        summary.update(absolute=len(points), wrong=sum(at(data, p) != at(actual, p) for p in points),
                       unexplained=len(moved ^ changes(actual, reference_image)))
        check(not summary["wrong"] and not summary["unexplained"], "combined register image")


if __name__ == "__main__":
    result = {}
    try:
        if sys.argv[1] == "generate":
            generate(result)
        else:
            compare(result)
    finally:
        print(json.dumps(result, indent=2))
