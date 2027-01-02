"""Evaluate the physical divider, including the sole table in the delivered image."""
import json
from pathlib import Path

from experiments.stage175.native.verify import require
from experiments.through197.kits.models import PACK, check_bundle, invoke

HERE = Path(__file__).resolve().parent
FEEDBACK = HERE.parents[2] / "stage187/logic/scarce/feedback"
MASK = (1 << 23) - 1


def placement(report, files):
    cells = json.loads(files["circuit.json"])["cells"]
    layout = json.loads(files["layout.json"])
    sites = report["device_bindings"]["sites"]
    bound = {sites[i]["name"]: c for i, c in zip(layout["sites"], cells, strict=True)}
    require(len(bound) == len(cells) == 56 and not any(layout["routes"].values()), "placement")
    require("-output-shadow" in report["mapping"], report["mapping"])
    local, copy, inv = bound["lit"], bound["pad"], bound["invert"]
    require((local["name"], copy["name"], inv["name"]) ==
            ("lit", "lit$output_shadow", "lit$output_inv"), "untraceable replica")
    require(local["kind"] == "adff_high_0" and copy["kind"] == "adff_high_0_ce_high",
            "sample edge, polarity or enable")
    clock = bound["clk"]["outputs"]["O"]
    root = bound["key_n"]["outputs"]["O"]
    release = bound["zero"]["outputs"]["O"]
    require(bound["zero"]["kind"] == "truth:0", "release constant")
    for name in ("stage", "release"):
        ff = bound[name]
        require(ff["kind"] == "adff_low_1" and ff["inputs"] == dict(CLK=clock, ARST=root, D=release), name)
        release = ff["outputs"]["Q"]
    for reg in [local, copy, *(bound[f"reg{i}"] for i in range(23))]:
        require(reg["inputs"]["CLK"] == clock and reg["inputs"]["ARST"] == release, reg)
    tick = bound["terminal"]["outputs"]["O"]
    require(copy["inputs"]["EN"] == tick == bound["toggle"]["inputs"]["I1"], "enable")
    require(bound["led"]["inputs"] == {"I": copy["outputs"]["Q"]}, "pad driver")
    require(local["outputs"]["Q"] == inv["inputs"]["I0"] == bound["toggle"]["inputs"]["I0"],
            "feedback")
    require(copy["inputs"]["D"] == inv["outputs"]["O"], "shadow D")
    require(bound["ten"]["inputs"] == {f"I{i}": bound[f"reg{i+10}"]["outputs"]["Q"]
                                        for i in range(4)}, "address order")
    return bound


def sample(sites, image, count, lamp):
    regs = [sites[f"reg{i}"] for i in range(23)]
    values = {reg["outputs"]["Q"]: count >> bit & 1 for bit, reg in enumerate(regs)}
    values[sites["lit"]["outputs"]["Q"]] = lamp
    for i in range(6):
        segment = sites[f"add{i}"]
        width = 4 if i else 3
        start = "in" if i else "1"
        end = "sum" if i == 5 else "out"
        require(segment["kind"] == f"adder:{width}:a:{start}:{end}", segment)
        data, output = segment["inputs"], segment["outputs"]
        carry = values[data["CI"]] if i else 1
        for j in range(width):
            a = values[data[f"A{j}"]]
            values[output[f"Q{j}"]] = a ^ carry
            carry &= a
        if i < 5:
            values[output["QCO"]] = carry

    gates = ["nibble", "ten", "middle", "eighteen", "upper", "bottom", "terminal", "toggle", "invert"]
    for name in gates + [s for s in sites if s.startswith("clear")]:
        gate = sites[name]
        data = gate["inputs"]
        address = sum(values[data[f"I{i}"]] << i for i in range(len(data)))
        if name == "ten":
            require(gate["kind"] == "lut", "missing programmable position")
            value = image[address // 8] >> (address % 8) & 1
        else:
            value = int(gate["kind"].removeprefix("truth:")[address])
        values[gate["outputs"]["O"]] = value

    next_count = sum(values[reg["inputs"]["D"]] << i for i, reg in enumerate(regs))
    local = values[sites["lit"]["inputs"]["D"]]
    shadow = sites["pad"]["inputs"]
    observed = values[shadow["D"]] if values[shadow["EN"]] else lamp
    return next_count, local, observed


def replay(sites, image, key):
    terminal = 5_996_927 + 1024 * key
    counts = {0, terminal - 1, terminal, terminal + 1, MASK}
    counts.update(terminal ^ (1 << i) for i in range(23))
    counts.update((terminal & ~(15 << 10)) | (row << 10) for row in range(16))
    for count in counts:
        for lamp in (0, 1):
            expected = (0, 1 - lamp, 1 - lamp) if count == terminal else ((count + 1) & MASK, lamp, lamp)
            actual = sample(sites, image, count, lamp)
            require(actual == expected, (key, count, lamp, actual, expected))
    require(sample(sites, bytes(2), terminal, 0) == (terminal + 1, 0, 0), "missed corrupted row")
    return 2 * len(counts)


def output_shadow(exe):
    data = (FEEDBACK / "device.toml").read_bytes()
    pins = (HERE / "divider.json").read_bytes()
    top = (HERE / "divider.xum").read_bytes()
    _, compiled = invoke(exe, {"data/device.toml": data}, "device", "compile", "data", "--out", "out")

    def deliver(model, key, error=None):
        files = {"divider.xum": top, "pins.json": pins, **model}
        return invoke(exe, files, "implement", "divider.xum", "-P", f"KEY={key}", "--device-data",
                      "data", "--pins", "pins.json", "--seed", "1", "--out", "out", error=error)

    text, packed = {"data/device.toml": data}, {"data/" + PACK: compiled[PACK]}
    cases = []
    first = None
    for key in (3, 0, 2, 1, 3):
        report, plain = deliver(text, key)
        receipt, binary = deliver(packed, key)
        for r, files in ((report, plain), (receipt, binary)):
            check_bundle(r, files, pins)
            bound = placement(r, files)
            image = files["image.bit"]
            require(image == (1 << key).to_bytes(2, "little"), image.hex())
            vectors = replay(bound, image, key)
        for name in ("image.bit", "layout.json", "circuit.json"):
            require(plain[name] == binary[name], (key, name))
        if first is None:
            first = binary
        elif key == 3:
            require(first == binary, "edit restoration")
        cases.append(dict(key=key, image=image.hex(), vectors=vectors, mapping=report["mapping"]))

    deliver(packed, 4, error="E_CONSTRAINT")
    for missing in ("invert", "pad"):
        cut = b"".join(line for line in data.splitlines(keepends=True)
                       if f'name="{missing}"'.encode() not in line)
        deliver({"data/device.toml": cut}, 3, error="E_IMPLEMENT")
    require(deliver(packed, 3)[1] == first, "fault recovery")
    return dict(cases=cases, missing_inverter="E_IMPLEMENT", missing_pad="E_IMPLEMENT",
                out_of_range="E_CONSTRAINT", restored=True)
