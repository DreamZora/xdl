"""Independent placement census, field binding and replay for divider control observations."""
from collections import Counter
from pathlib import Path
import json
import re
import sys
import tomllib

import check as reference
from divider import accessors, EDITS
from frames import check
from predict import predictor
from trees import endpoints, edges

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


if __name__ == "__main__":
    result = {}
    try:
        if sys.argv[1] == "generate":
            generate(result)
    finally:
        print(json.dumps(result, indent=2))
